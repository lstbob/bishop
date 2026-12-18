"""Publish the run state in one issue comment, for readers that have no access to the work folder."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from bishop import gh, notify
from bishop.state import RunState

MARKER = "<!-- bishop:state "
FIELDS = (
    "owner", "repo", "number", "stage", "node", "branch", "pr", "prs", "review_round", "ci_round",
    "cost_usd", "history", "started_at", "resume_after", "stop_text", "ci_url", "awaiting_merge",
    "held_files", "visits",
)


def _with_zone(text: str) -> str:
    if not text:
        return text
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return text
    if value.tzinfo is None:
        return value.astimezone().isoformat(timespec="seconds")
    return text


def snapshot(st: RunState) -> dict:
    data = {name: getattr(st, name) for name in FIELDS}
    data["started_at"] = _with_zone(data["started_at"])
    data["history"] = [{**e, "at": _with_zone(e["at"])} if "at" in e else dict(e) for e in st.history]
    return data


def render(st: RunState, now: datetime) -> str:
    now = now.astimezone(timezone.utc)
    payload = json.dumps(snapshot(st), separators=(",", ":")).replace("-->", "--\\u003e")
    return (
        f"**bishop status:** step `{st.node or 'start'}`, stage `{st.stage}` "
        f"(updated {now:%Y-%m-%d %H:%M} UTC)\n\n{notify.pr_line(st.owner, st.prs)}\n\n{MARKER}{payload} -->"
    )


def publish(st: RunState, enabled: bool, now: datetime, log=None) -> None:
    if not enabled:
        return
    body = render(st, now)
    try:
        if st.status_comment:
            gh.update_comment(st.owner, st.repo, st.status_comment, body)
        else:
            st.status_comment = gh.create_comment(st.owner, st.repo, st.number, body)
    except Exception as exc:
        if log:
            log(f"[{st.repo}#{st.number}] status comment failed: {type(exc).__name__}: {exc}")
