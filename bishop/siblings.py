"""Send the runs that wait for a merge back to the sync node when their base branch moves."""
from __future__ import annotations

from bishop import gh, state
from bishop.state import RunState


def _ref(st: RunState) -> str:
    return f"{st.owner}/{st.repo}#{st.number}"


def _claim(rd, merged: RunState) -> RunState | None:
    if not state.acquire_lock(rd):
        return None
    try:
        st = state.load(rd)
        if st is None or not st.awaiting_merge:
            return None
        st.awaiting_merge = False
        st.advance("ci_passed", f"the base branch moved: {_ref(merged)} was merged")
        st.node = "sync"
        state.save(st, rd)
        return st
    finally:
        state.release_lock(rd)


def after_merge(factory, merged: RunState) -> list[str]:
    repos = set(merged.prs) or {merged.repo}
    requeued: list[str] = []
    for other in state.list_all(factory.cfg.workdir):
        if other.owner != merged.owner or _ref(other) == _ref(merged):
            continue
        if not other.awaiting_merge or not set(other.prs) & repos:
            continue
        st = _claim(state.run_dir(factory.cfg.workdir, other.owner, other.repo, other.number), merged)
        if st is None:
            continue
        requeued.append(_ref(st))
        factory._log_plain(f"[{st.repo}#{st.number}] the base branch moved; back to the sync step")
        try:
            gh.edit_labels(st.owner, st.repo, st.number, [factory.cfg.trigger_label], ["bishop:ready"])
            gh.comment(
                st.owner, st.repo, st.number,
                f"**bishop:** {_ref(merged)} was merged into the base branch. Before a person merges "
                "the PRs of this issue, bishop merges the base branch into them and runs the gates and CI again.",
            )
        except Exception as exc:
            factory._log_plain(f"[{st.repo}#{st.number}] label or comment failed: {exc}")
    return requeued
