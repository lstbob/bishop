"""Publish the run state and the specification as issue comments, for readers that have no access to the work folder."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from bishop import gh, notify, speclint
from bishop.state import RunState

MARKER = "<!-- bishop:state "
SPEC_MARKER = "**bishop specification**"
MAX_SPEC_CHARS = 60_000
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


def render_spec(spec: dict) -> str:
    reqs, features = spec.get("requirements", []), spec.get("features", [])

    def body(features_text: str) -> str:
        return (
            f"{SPEC_MARKER}\n\n## Requirements (EARS)\n\n{speclint.render_requirements(reqs)}\n\n"
            f"## Features\n\n{features_text}\n\n## Traceability\n\n"
            f"{speclint.render_traceability(speclint.traceability(reqs, features))}"
        )

    text = body(speclint.render_features(features))
    if len(text) <= MAX_SPEC_CHARS:
        return text
    paths = "\n".join(f"- `{f['path']}`" for f in features)
    text = body(f"The scenarios are too long for a comment. Read them in these files:\n\n{paths}")
    if len(text) <= MAX_SPEC_CHARS:
        return text
    return text[:MAX_SPEC_CHARS] + "\n\nThe specification is too long for a comment; the rest is not shown."


def publish_spec(st: RunState, log=None) -> None:
    body = render_spec(st.plan)
    try:
        if st.spec_comment:
            gh.update_comment(st.owner, st.repo, st.spec_comment, body)
        else:
            st.spec_comment = gh.create_comment(st.owner, st.repo, st.number, body)
    except Exception as exc:
        if log:
            log(f"[{st.repo}#{st.number}] spec comment failed: {type(exc).__name__}: {exc}")
