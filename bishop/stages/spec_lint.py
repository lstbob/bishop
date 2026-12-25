"""Spec lint node; writes the spec files when the lint passes."""
from __future__ import annotations

import re
from pathlib import Path

from bishop import publish, speclint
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
        if not ctx.e2e_configured:
            _write(ctx.features_root(), feature["path"], content)
            continue
        system, other = _split_by_level(content)
        if other:
            _write(ctx.spec_features_root(), feature["path"], other)
        if system:
            _write(ctx.features_root(), feature["path"], _with_feature_tag(system, ctx.e2e.feature_tag))


def _write(root: Path, rel: str, content: str) -> None:
    target = (root / rel).resolve()
    if not target.is_relative_to(root.resolve()):
        raise Stop("needs_human", f"the feature path {rel} leaves the work tree")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)


_SCENARIO = re.compile(r"^\s*Scenario( Outline| Template)?:")


def _runs_on_a_system(scenario) -> bool:
    return any(lv in ("api", "ui") for lv in speclint.scenario_level_tags(scenario))


def _split_by_level(content: str) -> tuple[str, str]:
    parsed = speclint.parse_gherkin(content)
    on_system = [_runs_on_a_system(sc) for sc in parsed.scenarios]
    if not any(on_system):
        return "", content
    if all(on_system):
        return content, ""
    lines = content.splitlines(keepends=True)
    starts = []
    for i, line in enumerate(lines):
        if _SCENARIO.match(line):
            start = i
            while start > 0 and lines[start - 1].lstrip().startswith(("@", "#")):
                start -= 1
            starts.append(start)
    if len(starts) != len(on_system) or any(l.lstrip().startswith("Rule:") for l in lines):
        return content, ""
    head = "".join(lines[:starts[0]])
    blocks = ["".join(lines[a:b]) for a, b in zip(starts, starts[1:] + [len(lines)])]
    system = head + "".join(b for b, s in zip(blocks, on_system) if s)
    other = head + "".join(b for b, s in zip(blocks, on_system) if not s)
    return system.rstrip() + "\n", other.rstrip() + "\n"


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
    if not ctx.spec_only and not spec_cfg.approve:
        publish.publish_spec(st, f._log_plain)
    return "ok"
