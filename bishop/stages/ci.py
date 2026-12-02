"""CI watch node and CI fix node."""
from __future__ import annotations

import time

from bishop import gates, gh, gitops, state
from bishop.graph import Stop
from bishop.stages import converge


def _failure_detail(ctx, failed: list[str]) -> str:
    st = ctx.st
    lines = []
    for repo in failed:
        names = [
            c.get("name", "") for c in gh.pr_checks(st.owner, repo, st.prs[repo])
            if c.get("bucket") in ("fail", "cancel")
        ]
        lines.append(f"Failed CI jobs in {repo}: " + ", ".join(names))
        lines.append(gates.failure_excerpt(gh.failed_run_logs(st.owner, repo, ctx.branch_for(repo))))
    return "\n".join(lines)


def run(f, ctx) -> str:
    st, limits = ctx.st, f.cfg.limits
    start = time.time()
    while True:
        summaries = {}
        for repo, pr in st.prs.items():
            checks = gh.pr_checks(st.owner, repo, pr)
            summaries[repo] = gh.checks_summary(checks)
            links = [c for c in checks if c.get("link")]
            pick = next((c for c in links if c.get("bucket") == "fail"), links[0] if links else None)
            if pick:
                st.ci_url = pick["link"]
        elapsed = time.time() - start
        failed = [repo for repo, s in summaries.items() if s == "fail"]
        if failed:
            if st.ci_reruns < limits.max_ci_reruns:
                repo = failed[0]
                logs = gh.failed_run_logs(st.owner, repo, ctx.branch_for(repo))
                reason = gates.infra_reason(logs)
                if reason and gh.rerun_failed(st.owner, repo, ctx.branch_for(repo)):
                    st.ci_reruns += 1
                    f._log(
                        st,
                        f"CI failed in {repo} because of the infrastructure ({reason}); "
                        "running the failed jobs again",
                    )
                    state.save(st, ctx.rd)
                    time.sleep(limits.ci_poll_sec)
                    start = time.time()
                    continue
            if st.ci_round >= limits.max_ci_rounds:
                st.detail = _failure_detail(ctx, failed)
                raise Stop("needs_human", f"CI still fails after {limits.max_ci_rounds} fix rounds")
            st.ci_fail_repo = failed[0]
            return "failed"
        waiting = any(s == "pending" for s in summaries.values()) or (
            any(s == "none" for s in summaries.values()) and elapsed <= limits.ci_appear_grace_sec
        )
        if not waiting:
            missing = [
                repo for repo, s in summaries.items()
                if s == "none" and repo not in ctx.project.no_checks_repos
            ]
            if missing:
                raise Stop(
                    "needs_human",
                    f"no CI checks appeared for the PR in {', '.join(missing)} after "
                    f"{limits.ci_appear_grace_sec} s; add the repo to no_checks_repos if it has no CI",
                )
            return "ok"
        if elapsed > limits.ci_timeout_sec:
            raise Stop("needs_human", "CI timed out")
        time.sleep(limits.ci_poll_sec)


def fix(f, ctx) -> str:
    st = ctx.st
    st.ci_round += 1
    repo = st.ci_fail_repo or st.repo
    f._log(st, f"CI failed in {repo}; fix round {st.ci_round}")
    logs = gh.failed_run_logs(st.owner, repo, ctx.branch_for(repo))
    ctx.focus = repo
    try:
        converge.loop(
            f, ctx, "CI failure", "CI failed. Failed job log tail:\n```\n" + logs + "\n```", 2, "ci"
        )
        gitops.push(ctx.writable()[repo], ctx.branch_for(repo))
    finally:
        ctx.focus = ""
    gh.comment(st.owner, repo, st.prs[repo], f"**bishop autofix — CI round {st.ci_round}:** pushed a fix.")
    state.save(st, ctx.rd)
    time.sleep(f.cfg.limits.ci_poll_sec)
    return "ok"
