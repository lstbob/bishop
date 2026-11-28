"""Claim and workspace node."""
from __future__ import annotations

import shutil
from pathlib import Path

from bship import gitops, state


def run(f, ctx) -> str:
    st, project, cfg = ctx.st, ctx.project, f.cfg
    f.claim(ctx)
    mirror = gitops.ensure_mirror(cfg.workdir, st.owner, st.repo)
    st.branch = st.branch or f"bship/{st.number}-{gitops.slugify(ctx.issue.title)}"
    gitops.add_worktree(mirror, ctx.wt, st.branch, project.default_branch)
    if ctx.e2e_repo:
        e2e_mirror = gitops.ensure_mirror(cfg.workdir, st.owner, ctx.e2e_repo)
        gitops.add_worktree(e2e_mirror, ctx.e2e_wt, st.branch, project.default_branch)
    for name in project.context_repos:
        if name in (st.repo, ctx.e2e_repo):
            continue
        m = gitops.ensure_mirror(cfg.workdir, st.owner, name)
        gitops.add_detached(m, ctx.rd / name, project.default_branch)
    for file in project.context_files:
        src = Path(file)
        if src.exists():
            shutil.copy2(src, ctx.rd / src.name)
    state.save(st, ctx.rd)
    return "ok"
