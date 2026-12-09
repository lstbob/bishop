"""Finish node."""
from __future__ import annotations

from bishop import gh, gitops, globs, release, siblings, state
from bishop.graph import Stop


def held_files(ctx, patterns: list[str]) -> list[str]:
    if not patterns:
        return []
    held: set[str] = set()
    for repo, wt in ctx.writable().items():
        for _, path in globs.changed_files(wt, ctx.base_for(repo)):
            if globs.any_match(path, patterns):
                held.add(f"{repo}/{path}")
    return sorted(held)


def run(f, ctx) -> str:
    st, cfg, project = ctx.st, f.cfg, ctx.project
    released: dict[str, str] = {}
    held = held_files(ctx, project.review_paths) if cfg.auto_merge else []
    merge = cfg.auto_merge and not held
    if merge:
        try:
            for repo, pr in st.prs.items():
                gh.pr_ready(st.owner, repo, pr)
                gh.pr_merge(st.owner, repo, pr)
                gh.edit_labels(st.owner, repo, pr, ["bishop:merged"], [])
        except Exception as exc:
            raise Stop("needs_human", f"merge failed: {exc}")
        if cfg.auto_release and project.branching == "gitflow":
            try:
                for repo in st.prs:
                    mirror = gitops.ensure_mirror(cfg.workdir, st.owner, repo)
                    version = release.release(
                        st.owner, repo, mirror, project.develop_branch, project.default_branch,
                        timeout_sec=cfg.limits.ci_timeout_sec,
                        poll_sec=cfg.limits.ci_poll_sec,
                        grace_sec=cfg.limits.ci_appear_grace_sec,
                        allow_no_checks=repo in project.no_checks_repos,
                    )
                    if version:
                        released[repo] = version
                        f._log(st, f"released {repo} {version}")
            except Exception as exc:
                raise Stop("needs_human", f"release failed: {exc}")
        gh.edit_labels(st.owner, st.repo, st.number, ["bishop:merged"], ["bishop:in-progress"])
    else:
        for repo, pr in st.prs.items():
            if held:
                gh.pr_ready(st.owner, repo, pr)
            gh.edit_labels(st.owner, repo, pr, ["bishop:ready"], [])
        gh.edit_labels(st.owner, st.repo, st.number, ["bishop:ready"], ["bishop:in-progress"])
    st.awaiting_merge = not merge
    st.held_files = held
    st.stop_text = ""
    if held:
        tail = (
            "bishop did not merge the PRs. They change files that need a review by a person "
            "(`review_paths`):\n"
            + "\n".join(f"- `{p}`" for p in held)
            + "\nA person merges the PRs.\n"
        )
    elif not merge:
        tail = "A human merges the PRs.\n"
    elif released:
        tail = (
            "bishop merged the PRs and released them: "
            + ", ".join(f"{r} v{v}" for r, v in released.items()) + ".\n"
        )
    else:
        tail = "bishop merged the PRs.\n"
    verdict = st.reviews[-1].get("verdict", "n/a") if st.reviews else "n/a"
    m = st.models
    pr_lines = "\n".join(f"- {repo}#{pr}" for repo, pr in st.prs.items())
    text = (
        f"**bishop shipped PRs for this issue:**\n{pr_lines}\n\n"
        f"- Complexity: {st.complexity} · spec: {m['plan']} · tests: {m['tests']} · "
        f"implement: {m['implement']} · review: {m['review']} · fix: {m['fix']}\n"
        f"- Review rounds: {st.review_round} · CI fix rounds: {st.ci_round}\n"
        f"- Last review verdict: {verdict}\n"
        f"- Agent cost (reported by Claude Code): ${st.cost_usd:.2f}\n\n"
        + tail
    )
    if merge:
        gh.close_issue(st.owner, st.repo, st.number, text)
    else:
        gh.comment(st.owner, st.repo, st.number, text)
    st.advance("done")
    state.save(st, ctx.rd)
    f._log(st, "done: " + ", ".join(f"{r}#{n}" for r, n in st.prs.items()))
    if merge:
        _after_merge(f, st)
    _notify(f, ctx, merge, held, released)
    return "ok"


def _after_merge(f, st) -> None:
    try:
        siblings.after_merge(f, st)
    except Exception as exc:
        f._log(st, f"the check of the other runs failed: {exc}")


def _notify(f, ctx, merge: bool, held: list[str], released: dict[str, str]) -> None:
    if merge:
        event, reason = "done", "bishop merged the PRs"
        if released:
            reason += " and released " + ", ".join(f"{r} v{v}" for r, v in released.items())
    elif held:
        event, reason = "review_needed", "the PR changes files that need a review by a person: " + ", ".join(held)
    else:
        event, reason = "review_needed", "auto_merge is off; a person merges the PR"
    try:
        f.notify_run(ctx, event, event, reason)
    except Exception as exc:
        f._log(ctx.st, f"notify failed: {exc}")
