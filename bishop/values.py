"""Values for prompt templates."""
from __future__ import annotations

from bishop import context as context_mod
from bishop import prbody, prompts, review, speclint

NO_E2E_HINT = "No e2e suite is configured. Write the features anyway; they document the acceptance."


def bullets(items: list[str], empty: str = "- none") -> str:
    return "\n".join(f"- {i}" for i in items) if items else empty


def all_entries(st) -> list[dict]:
    return st.gates + ([st.red_check] if st.red_check else [])


def prompt_values(f, ctx, **extra: str) -> dict[str, str]:
    st, project, spec = ctx.st, ctx.project, ctx.st.plan
    if ctx.wt.exists():
        from bishop.stages import gates as gate_stage
        gates = gate_stage.project_gates(f, ctx)
    else:
        gates = f.cfg.gates_for(project, st.repo, None)
    shown = [
        f"{g.name}: {cmd}" for g in gates
        if g.kind != "format" and not g.name.startswith("e2e") for cmd in g.run
    ]
    ctx_file = ctx.rd / "context.md"
    text = ctx_file.read_text() if ctx_file.exists() else ""
    progress = ctx.rd / "progress.md"
    reqs, features = spec.get("requirements", []), spec.get("features", [])
    values = {
        "owner": st.owner,
        "repo": st.repo,
        "number": str(st.number),
        "issue_title": prompts.untrusted("issue-title", ctx.issue.title) if ctx.issue else "",
        "issue_body": prompts.untrusted("issue-body", ctx.issue.body) if ctx.issue else "",
        "branch": st.branch,
        "base": ctx.base,
        "run_dir": str(ctx.rd),
        "context_repos": ", ".join(project.context_repos) or "none",
        "verify_commands": bullets(shown),
        "plan": spec.get("plan_markdown", ""),
        "acceptance": bullets(spec.get("acceptance", [])),
        "files": bullets(spec.get("files", [])),
        "test_strategy": spec.get("test_strategy", "behaviour_change"),
        "tests_to_add": bullets(spec.get("tests_to_add", [])),
        "requirements": speclint.render_requirements(reqs),
        "features": speclint.render_features(features),
        "context": context_mod.cut(text),
        "test_globs": ", ".join(project.test_proof.test_globs),
        "e2e_root": str(ctx.e2e_wt or ctx.wt),
        "e2e_hint": ctx.e2e.hint if ctx.e2e_configured and ctx.e2e.hint else NO_E2E_HINT,
        "worktrees": bullets([str(p) for p in ctx.writable().values()]),
        "traceability": speclint.render_traceability(
            speclint.traceability(reqs, features), prbody.level_results(all_entries(st))
        ),
        "gates_table": review.render_gates_table(all_entries(st)),
        "progress": progress.read_text() if progress.exists() else "none",
        "iteration": str(st.iteration),
        "trigger": "",
        "findings": "",
        "impl_notes": st.impl.get("notes_for_reviewer", ""),
        "round": str(st.review_round),
        "previous_reviews": "none",
        "review_scope": "",
    }
    values.update(extra)
    return values
