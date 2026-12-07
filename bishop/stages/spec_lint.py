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
    for feature in features:
        content = feature["content"].rstrip() + "\n"
        if ctx.e2e_configured and not _runs_on_a_system(content):
            root = ctx.spec_features_root()
        else:
            root = ctx.features_root()
            if ctx.e2e_configured:
                content = _with_feature_tag(content, ctx.e2e.feature_tag)
        path = root / feature["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def _runs_on_a_system(content: str) -> bool:
    parsed = speclint.parse_gherkin(content)
    return any(lv in ("api", "ui") for sc in parsed.scenarios for lv in speclint.scenario_level_tags(sc))


def _with_feature_tag(content: str, tag: str) -> str:
    if not tag or tag in speclint.parse_gherkin(content).tags:
        return content
    lines = content.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.lstrip().startswith("Feature:"):
            return "".join(lines[:i]) + tag + "\n" + "".join(lines[i:])
    return content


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
