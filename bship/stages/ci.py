"""CI watch node and CI fix node."""
from __future__ import annotations

import time

from bship import gh, gitops, state
from bship.graph import Stop
from bship.stages import converge


def run(f, ctx) -> str:
    st, limits = ctx.st, f.cfg.limits
    start = time.time()
    while True:
        summaries = {
            repo: gh.checks_summary(gh.pr_checks(st.owner, repo, pr)) for repo, pr in st.prs.items()
        }
        elapsed = time.time() - start
        failed = [repo for repo, s in summaries.items() if s == "fail"]
        if failed:
            if st.ci_round >= limits.max_ci_rounds:
                raise Stop("needs_human", f"CI still fails after {limits.max_ci_rounds} fix rounds")
            st.ci_fail_repo = failed[0]
            return "failed"
        waiting = any(s == "pending" for s in summaries.values()) or (
            any(s == "none" for s in summaries.values()) and elapsed <= limits.ci_appear_grace_sec
        )
        if not waiting:
            return "ok"
        if elapsed > limits.ci_timeout_sec:
            raise Stop("needs_human", "CI timed out")
        time.sleep(limits.ci_poll_sec)


def fix(f, ctx) -> str:
    st = ctx.st
    st.ci_round += 1
    repo = st.ci_fail_repo or st.repo
    f._log(st, f"CI failed in {repo}; fix round {st.ci_round}")
    logs = gh.failed_run_logs(st.owner, repo, st.branch)
    ctx.focus = repo
    try:
        converge.loop(
            f, ctx, "CI failure", "CI failed. Failed job log tail:\n```\n" + logs + "\n```", 2, "ci"
        )
        gitops.push(ctx.writable()[repo], st.branch)
    finally:
        ctx.focus = ""
    gh.comment(st.owner, repo, st.prs[repo], f"**bship autofix — CI round {st.ci_round}:** pushed a fix.")
    state.save(st, ctx.rd)
    time.sleep(f.cfg.limits.ci_poll_sec)
    return "ok"
