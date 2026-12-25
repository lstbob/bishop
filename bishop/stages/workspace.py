"""Claim and workspace node."""
from __future__ import annotations

import shutil
from pathlib import Path

from bishop import branching, gitops, shell, state
from bishop import env as envmod
from bishop.config import split_context_file
from bishop.graph import Stop
from bishop.stages import sync

SYNC_NODES = {"ci", "ci_fix", "sync", "finish"}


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
    refresh_context(f, ctx)
    state.save(st, ctx.rd)
    return "ok"


def prepare(f, ctx) -> None:
    """Run the project prepare commands in each writable worktree, with the gate environment."""
    if ctx.prepared or not ctx.project.prepare:
        return
    ctx.prepared = True
    env = envmod.gate_env(f.cfg.agent.keep_env, f.cfg.workdir)
    for repo, wt in ctx.writable().items():
        if wt is None or not wt.exists():
            continue
        for cmd in ctx.project.prepare:
            code, out = shell.run_shell(cmd, wt, f.cfg.limits.verify_timeout_sec, base=env)
            if code != 0:
                f._log(ctx.st, f"prepare failed in {repo}: `{cmd}`: {shell.tail(out, 5)}")


def refresh_context(f, ctx) -> None:
    st, project = ctx.st, ctx.project
    for name in project.context_repos:
        if name in (st.repo, ctx.e2e_repo):
            continue
        m = gitops.ensure_mirror(f.cfg.workdir, st.owner, name)
        gitops.add_detached(
            m, ctx.rd / name,
            branching.read_branch(project, gitops.remote_branch_exists(m, project.develop_branch)),
        )
    copy_context_files(f, ctx)


def copy_context_files(f, ctx) -> None:
    """Copy the context files into the run folder. A missing file stops the run before any agent call."""
    project = ctx.project
    for entry in project.context_files:
        repo, path = split_context_file(entry)
        if not repo:
            src = Path(path)
            if not src.is_file():
                raise Stop("needs_human", f"the context file {path} does not exist on this computer")
            shutil.copy2(src, ctx.rd / src.name)
            continue
        mirror = gitops.ensure_mirror(f.cfg.workdir, ctx.st.owner, repo)
        branch = branching.read_branch(project, gitops.remote_branch_exists(mirror, project.develop_branch))
        text = gitops.read_file(mirror, branch, path)
        if text is None:
            raise Stop("needs_human", f"the context file {path} does not exist in {repo} on {branch}")
        (ctx.rd / Path(path).name).write_text(text)


def adopt_remote_commits(f, ctx) -> None:
    st = ctx.st
    adopted, merged = [], []
    for repo, wt in ctx.writable().items():
        if not wt.exists():
            continue
        branch = ctx.branch_for(repo)
        result = gitops.adopt_remote(wt, branch)
        if result == "conflict":
            raise Stop("needs_human", f"the commits on origin/{branch} conflict with the run in {repo}")
        if result == "updated":
            adopted.append(repo)
            if repo in st.tests_commit:
                st.tests_commit[repo] = shell.run(["git", "-C", str(wt), "rev-parse", "HEAD"]).stdout.strip()
        if st.node not in SYNC_NODES and sync.base_moved(ctx, repo, wt):
            sync.merge_base(f, ctx, repo, wt)
            merged.append(repo)
    if adopted:
        f._log(st, "took the new commits from the remote branch into " + ", ".join(adopted))
    if adopted or merged:
        st.gates = []
        state.save(st, ctx.rd)
