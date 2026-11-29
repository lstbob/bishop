"""Claim and workspace node."""
from __future__ import annotations

import shutil
from pathlib import Path

from bishop import branching, gitops, state


def run(f, ctx) -> str:
    st, project, cfg = ctx.st, ctx.project, f.cfg
    f.claim(ctx)
    mirror = gitops.ensure_mirror(cfg.workdir, st.owner, st.repo)
    slug = gitops.slugify(ctx.issue.title)
    if not st.branch:
        plan = branching.plan_branch(
            ctx.issue.title, ctx.issue.labels, st.number, slug, project,
            gitops.remote_branch_exists(mirror, project.develop_branch),
        )
        if plan.warning:
            f._log(st, plan.warning)
        st.branch, st.base, st.kind = plan.name, plan.base, plan.kind
    gitops.add_worktree(mirror, ctx.wt, st.branch, ctx.base)
    if ctx.e2e_repo:
        e2e_mirror = gitops.ensure_mirror(cfg.workdir, st.owner, ctx.e2e_repo)
        if not st.e2e_branch:
            e2e_plan = branching.plan_branch(
                ctx.issue.title, ctx.issue.labels, st.number, slug, project,
                gitops.remote_branch_exists(e2e_mirror, project.develop_branch),
            )
            st.e2e_branch = branching.companion_branch(e2e_plan.kind, st.repo, st.number, slug)
            st.e2e_base = e2e_plan.base
        gitops.add_worktree(e2e_mirror, ctx.e2e_wt, st.e2e_branch, ctx.base_for(ctx.e2e_repo))
    for name in project.context_repos:
        if name in (st.repo, ctx.e2e_repo):
            continue
        m = gitops.ensure_mirror(cfg.workdir, st.owner, name)
        gitops.add_detached(
            m, ctx.rd / name,
            branching.read_branch(project, gitops.remote_branch_exists(m, project.develop_branch)),
        )
    for file in project.context_files:
        src = Path(file)
        if src.exists():
            shutil.copy2(src, ctx.rd / src.name)
    state.save(st, ctx.rd)
    return "ok"
