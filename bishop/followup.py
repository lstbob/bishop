"""Follow-up for runs that wait for a person to merge their PRs."""
from __future__ import annotations

from bishop import gh, gitops, notify, release, siblings, state
from bishop.state import RunState


def _ref(st: RunState) -> str:
    return f"{st.owner}/{st.repo}#{st.number}"


def _send(factory, st: RunState, event: str, title: str, why: str, next_step: str) -> None:
    cfg = factory.cfg
    now = factory.now()
    body = notify.render_body(
        now=now, ref=_ref(st), issue_url="", prs=[f"{repo}#{pr}" for repo, pr in st.prs.items()],
        why=why, detail="", run_folder=str(state.run_dir(cfg.workdir, st.owner, st.repo, st.number)),
        cost=st.cost_usd, next=next_step,
    )
    notify.send(cfg, event, title, body, factory._log_plain, now, ref=_ref(st))


def _release(cfg, st: RunState) -> dict[str, str]:
    released: dict[str, str] = {}
    if not cfg.auto_release:
        return released
    project = cfg.project_for(st.owner, st.repo)
    if project.branching != "gitflow":
        return released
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
    return released


def _check_one(factory, st: RunState) -> None:
    cfg = factory.cfg
    ref = _ref(st)
    rd = state.run_dir(cfg.workdir, st.owner, st.repo, st.number)
    states = {repo: gh.pr_state(st.owner, repo, pr) for repo, pr in st.prs.items()}
    if any(s == "CLOSED" for s in states.values()):
        st.awaiting_merge = False
        gh.comment(
            st.owner, st.repo, st.number,
            "bishop: a PR of this run was closed without a merge. The run ends here.",
        )
        gh.edit_labels(st.owner, st.repo, st.number, [], ["bishop:ready"])
        state.save(st, rd)
        factory._log_plain(f"follow-up {ref}: a PR was closed without a merge")
        return
    if not all(s == "MERGED" for s in states.values()):
        return
    try:
        released = _release(cfg, st)
    except Exception as exc:
        factory._log_plain(f"follow-up {ref}: release failed: {exc}")
        st.awaiting_merge = False
        state.save(st, rd)
        _send(
            factory, st, "failed", f"bishop: {ref} release failed after merge", str(exc),
            "Release develop into main by hand.",
        )
        gh.comment(st.owner, st.repo, st.number, f"**bishop could not release:** {exc}")
        return
    for repo, pr in st.prs.items():
        gh.edit_labels(st.owner, repo, pr, ["bishop:merged"], ["bishop:ready"])
    links = ", ".join(f"{st.owner}/{repo}#{pr}" for repo, pr in st.prs.items())
    if released:
        versions = ", ".join(f"{repo} v{version}" for repo, version in released.items())
        tail, why = f"bishop released them: {versions}.", "merged by a person and released"
    else:
        tail, why = "bishop found nothing to release.", "merged by a person; nothing to release"
    gh.close_issue(st.owner, st.repo, st.number, f"A person merged the PRs: {links}. {tail}")
    gh.edit_labels(st.owner, st.repo, st.number, ["bishop:merged"], ["bishop:ready"])
    st.awaiting_merge = False
    st.held_files = []
    state.save(st, rd)
    factory._log_plain(f"follow-up {ref}: {why}")
    try:
        siblings.after_merge(factory, st)
    except Exception as exc:
        factory._log_plain(f"follow-up {ref}: the check of the other runs failed: {exc}")
    _send(factory, st, "done", notify.stop_title(ref, "done", why), why, notify.next_step("done", ref))


def check_awaiting(factory) -> None:
    try:
        waiting = [st for st in state.list_all(factory.cfg.workdir) if st.awaiting_merge]
    except Exception as exc:
        factory._log_plain(f"follow-up: the run list failed: {exc}")
        return
    for st in waiting:
        try:
            _check_one(factory, st)
        except Exception as exc:
            factory._log_plain(f"follow-up {_ref(st)}: {exc}")
