"""Spec node: requirements, features and plan from the issue."""
from __future__ import annotations

from bishop.config import TIER_ROLES

import json

from bishop import agent, prompts
from bishop.graph import Stop


def _suffix(ctx) -> str:
    st, parts = ctx.st, ""
    if st.spec_feedback:
        parts += "\n\n## Feedback from a human\n\n" + prompts.untrusted("human-feedback", st.spec_feedback)
    if st.lint_errors:
        parts += (
            "\n\n## Lint errors from bishop\n\n" + "\n".join(f"- {e}" for e in st.lint_errors)
            + "\n\nPrevious specification:\n```json\n" + json.dumps(st.plan, indent=2) + "\n```"
        )
    return parts


def _call(f, ctx, model: str, name: str):
    return f.call(
        ctx, role="spec", model=model, prompt="spec", schema=agent.SPEC_SCHEMA,
        log_name=name, read_only=True, suffix=_suffix(ctx), session="spec",
    )


def _rated(f, ctx) -> str:
    st, cfg = ctx.st, f.cfg
    if ctx.complexity_override:
        return ctx.complexity_override
    if not st.rated:
        if not cfg.models.rate:
            st.rated = "medium"
        else:
            result = f.call(
                ctx, role="rate", model=cfg.models.rate, prompt="rate", schema=agent.RATE_SCHEMA,
                log_name="rate", read_only=True,
            )
            st.rated = result.data.get("complexity", "medium")
            f._log(st, f"rated {st.rated}: {result.data.get('reason', '')}")
    return st.rated


def run(f, ctx) -> str:
    st, cfg = ctx.st, f.cfg
    retry = bool(st.lint_errors) and bool(st.models)
    if retry:
        model = st.models["plan"]
    else:
        model = cfg.models.plan_escalate if _rated(f, ctx) == "complex" else cfg.models.plan
    f._log(st, "specifying")
    result = _call(f, ctx, model, f"spec-{st.spec_fixes}")
    data = result.data
    st.plan = data
    st.spec_feedback = ""
    (ctx.rd / "plan.md").write_text(data.get("plan_markdown", ""))
    if data.get("decision") == "needs_human":
        raise Stop("needs_human", "spec: " + data.get("reason", ""))
    st.complexity = ctx.complexity_override or data.get("complexity", "medium")
    st.models = {
        "plan": model,
        **{role: cfg.model_for(st.complexity, role) for role in sorted(TIER_ROLES)},
    }
    return "ok"
