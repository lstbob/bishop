"""Spec lint node; writes the spec files when the lint passes."""
from __future__ import annotations

from bishop import speclint
from bishop.graph import Stop


def write_spec(ctx) -> None:
    spec = ctx.st.plan
    reqs, features = spec.get("requirements", []), spec.get("features", [])
    text = "# Requirements\n\n" + speclint.render_requirements(reqs) + "\n"
    (ctx.rd / "spec").mkdir(parents=True, exist_ok=True)
    (ctx.rd / "spec" / "requirements.md").write_text(text)
    if ctx.project.spec.commit:
        target = ctx.wt / ctx.spec_dir()
        target.mkdir(parents=True, exist_ok=True)
        (target / "requirements.md").write_text(text)
    root = ctx.features_root()
    for feature in features:
        path = root / feature["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(feature["content"].rstrip() + "\n")


def run(f, ctx) -> str:
    st = ctx.st
    spec_cfg = ctx.project.spec
    errors = speclint.lint_strategy(
        st.plan, ctx.issue.title, ctx.issue.labels, spec_cfg.docs_globs,
        spec_cfg.bug_labels, spec_cfg.bug_title_prefixes,
    ) + speclint.lint_spec(st.plan)
    st.lint_errors = errors
    if errors:
        st.spec_fixes += 1
        f._log(st, f"spec lint: {len(errors)} errors")
        if st.spec_fixes > f.cfg.limits.max_spec_fixes:
            raise Stop("needs_human", "spec lint: " + "; ".join(errors[:3]))
        return "errors"
    write_spec(ctx)
    return "ok"
