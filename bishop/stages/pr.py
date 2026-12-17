"""Pull request node: one PR per changed repository."""
from __future__ import annotations

import re

from bishop import gh, gitops, globs, guards, prbody, shell, state
from bishop.graph import Stop
from bishop.shell import CommandError
from bishop.stages import gates as gate_stage
from bishop.values import all_entries


def _ahead(wt, base: str) -> int:
    out = shell.run(["git", "-C", str(wt), "rev-list", "--count", f"origin/{base}..HEAD"]).stdout
    return int(out.strip() or 0)


def pr_title(issue_title: str, commit_subject: str, number: int) -> str:
    text = re.sub(r"^\s*\[[^\]]*\]\s*", "", issue_title)
    text = re.sub(r"\s*\(Part of [^)]*\)\s*$", "", text).strip()
    return text or commit_subject or f"Implement #{number}"


def _open(f, ctx, repo: str, wt, title: str, body: str) -> int:
    st = ctx.st
    branch = ctx.branch_for(repo)
    gate_stage.check_branch(ctx, repo, wt)
    gitops.push(wt, branch)
    existing = gh.find_pr(st.owner, repo, branch)
    if existing:
        gh.edit_pr(st.owner, repo, existing, title, body)
        gh.pr_ready(st.owner, repo, existing)
        try:
            gh.edit_labels(st.owner, repo, existing, [], ["bishop:needs-human"])
        except CommandError:
            pass
        return existing
    return gh.create_pr(st.owner, repo, branch, ctx.base_for(repo), title=title, body=body, draft=False)


def run(f, ctx) -> str:
    st, project = ctx.st, ctx.project
    base = ctx.base
    footer = f.cfg.pr_footer
    spec = st.plan
    changed = [p for _, p in globs.changed_files(ctx.wt, base)]
    outside = guards.outside_plan(
        changed, spec.get("files", []), project.test_proof.test_globs, [project.spec.dir]
    )
    title = pr_title(ctx.issue.title if ctx.issue else "", st.impl.get("commit_subject", ""), st.number)
    reqs, features = spec.get("requirements", []), spec.get("features", [])

    def issue_body(companion: str) -> str:
        return prbody.render_issue_pr_body(
            impl_body=st.impl.get("pr_body", ""), number=st.number, reqs=reqs, features=features,
            entries=all_entries(st), outside=outside, companion=companion,
            e2e_configured=ctx.e2e_configured, footer=footer,
            security=st.security_reviews[-1] if st.security_reviews else None,
            hotfix=st.kind == "hotfix",
        )

    main_pr = None
    if _ahead(ctx.wt, base):
        main_pr = _open(f, ctx, st.repo, ctx.wt, title, issue_body(""))
        st.prs[st.repo] = main_pr
        st.pr = main_pr
    if ctx.e2e_repo and _ahead(ctx.e2e_wt, ctx.base_for(ctx.e2e_repo)):
        companion = f"{st.owner}/{st.repo}#{main_pr}" if main_pr else ""
        body = prbody.render_e2e_pr_body(
            owner=st.owner, repo=st.repo, number=st.number, features=features,
            companion=companion, footer=footer,
        )
        e2e_pr = _open(f, ctx, ctx.e2e_repo, ctx.e2e_wt, f"E2E scenarios for #{st.number}", body)
        st.prs[ctx.e2e_repo] = e2e_pr
        if main_pr:
            gh.edit_pr_body(st.owner, st.repo, main_pr, issue_body(f"{st.owner}/{ctx.e2e_repo}#{e2e_pr}"))
    first = st.prs.get(st.repo) or next(iter(st.prs.values()), None)
    board = project.board
    if board.number:
        gh.board_set_status(
            board.owner or st.owner, board.number, ctx.issue.url, board.status_field, board.in_review
        )
    target = st.repo if st.repo in st.prs else next(iter(st.prs), None)
    if target:
        for comment in st.pending_comments:
            gh.comment(st.owner, target, st.prs[target], comment)
    st.pending_comments = []
    if not st.prs:
        raise Stop("needs_human", "no branch has a commit ahead of its base, so bishop opened no PR")
    state.save(st, ctx.rd)
    f._log(st, "opened " + ", ".join(f"{r}#{n}" for r, n in st.prs.items()))
    return "ok"
