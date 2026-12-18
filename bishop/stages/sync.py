"""Sync node: merge the base branch into the PR branches before the merge."""
from __future__ import annotations

from pathlib import Path

from bishop import agent, gh, gitops, guards, shell, state
from bishop.graph import Stop
from bishop.stages import gates as gate_stage


def _git(wt: Path, *args: str):
    return shell.run(["git", "-C", str(wt), *args], check=False)


def _has_markers(path: Path) -> bool:
    if not path.is_file():
        return False
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("<<<<<<< ") or line.startswith(">>>>>>> ") or line == "=======":
            return True
    return False


def base_moved(ctx, repo: str, wt: Path) -> bool:
    base = ctx.base_for(repo)
    shell.run(["git", "-C", str(wt), "fetch", "origin", base])
    return _git(wt, "merge-base", "--is-ancestor", f"origin/{base}", "HEAD").returncode != 0


def merge_base(f, ctx, repo: str, wt: Path) -> None:
    st = ctx.st
    base = ctx.base_for(repo)
    f._log(st, f"merging origin/{base} into {repo}")
    proc = _git(wt, "merge", "--no-edit", f"origin/{base}")
    if proc.returncode != 0:
        conflicts = [
            c for c in _git(wt, "diff", "--name-only", "--diff-filter=U").stdout.splitlines() if c
        ]
        if not conflicts:
            raise Stop(
                "needs_human",
                f"the merge of origin/{base} failed in {repo}: "
                + shell.tail((proc.stdout or "") + (proc.stderr or ""), 5),
            )
        snap = guards.snapshot(wt)
        data = f.call(
            ctx, role="fix", model=st.models["fix"], prompt="sync", schema=agent.IMPL_SCHEMA,
            log_name=f"sync-{st.sync_round}", read_only=False,
            extra={"repo": repo, "base": base, "conflicts": "\n".join(f"- `{c}`" for c in conflicts)},
        ).data
        guards.restore_snapshot(
            wt, snap, lambda m: f._log(st, m), what="change by the conflict agent outside the conflicts", keep=conflicts,
        )
        left = [c for c in conflicts if _has_markers(wt / c)]
        if data.get("status") != "done" or left:
            raise Stop("needs_human", f"merge conflicts in {repo} remain: " + ", ".join(left or conflicts))
        shell.run(["git", "-C", str(wt), "add", "-A"])
        shell.run(["git", "-C", str(wt), "commit", "--no-edit"])
    if repo in st.tests_commit:
        st.tests_commit[repo] = shell.run(["git", "-C", str(wt), "rev-parse", "HEAD"]).stdout.strip()


def run(f, ctx) -> str:
    st = ctx.st
    updated = False
    for repo, wt in ctx.writable().items():
        if repo not in st.prs:
            continue
        moved = base_moved(ctx, repo, wt)
        if not moved and repo not in st.sync_pending:
            continue
        base = ctx.base_for(repo)
        if moved:
            st.sync_round += 1
            if st.sync_round > f.cfg.limits.max_sync_rounds:
                raise Stop("needs_human", f"the base branch moved {st.sync_round - 1} times during the run")
            merge_base(f, ctx, repo, wt)
        if repo not in st.sync_pending:
            st.sync_pending.append(repo)
        state.save(st, ctx.rd)
        entries, failed = gate_stage.gate_pass(f, ctx)
        st.gates = entries
        if failed:
            raise Stop("needs_human", f"the {failed['gate']} gate fails after the merge of origin/{base} in {repo}")
        if guards.changed_paths(wt):
            gitops.commit_all(wt, f"Format after the merge of {base}", "", f.cfg.commit_trailer)
        gate_stage.check_branch(ctx, repo, wt)
        gitops.push(wt, ctx.branch_for(repo))
        if repo in st.tests_commit:
            st.tests_commit[repo] = shell.run(["git", "-C", str(wt), "rev-parse", "HEAD"]).stdout.strip()
        st.sync_pending.remove(repo)
        updated = True
        gh.comment(st.owner, repo, st.prs[repo], f"**bishop sync:** merged `{base}` into this branch; CI runs again.")
    state.save(st, ctx.rd)
    return "updated" if updated else "ok"
