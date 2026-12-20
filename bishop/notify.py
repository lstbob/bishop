"""Notifications through a GitHub workflow and an optional shell hook."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path

from bishop import shell
from bishop import env as envmod
from bishop.config import Config
from bishop.redact import redact

MAX_BODY = 60000
DEDUP_HOURS = 24
_lock = threading.Lock()


def _sent_path(workdir: Path) -> Path:
    return workdir / "notify-sent.jsonl"


def _key(event: str, title: str) -> str:
    return f"{event}\t{title}"


def already_sent(workdir: Path, event: str, title: str, now: datetime) -> bool:
    path = _sent_path(workdir)
    if not path.is_file():
        return False
    cutoff = now - timedelta(hours=DEDUP_HOURS)
    for line in path.read_text().splitlines():
        try:
            entry = json.loads(line)
            when = datetime.fromisoformat(entry["at"])
        except (ValueError, KeyError, TypeError):
            continue
        if when.tzinfo is None:
            when = when.astimezone()
        if entry.get("key") == _key(event, title) and when >= cutoff:
            return True
    return False


def _record(workdir: Path, event: str, title: str, now: datetime) -> None:
    line = json.dumps({"at": now.isoformat(timespec="seconds"), "key": _key(event, title)})
    with _sent_path(workdir).open("a") as handle:
        handle.write(line + "\n")


SHORT_REASON = 160


def short_reason(text: str, limit: int = SHORT_REASON) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    end = text.find(". ")
    if end != -1 and end + 1 <= limit:
        return text[: end + 1]
    cut = text.rfind(" ", 0, limit - 1)
    if cut <= 0:
        cut = limit - 1
    return text[:cut] + "…"


def stop_title(ref: str, stage: str, reason: str) -> str:
    short = reason.replace("\n", " ")
    short = short if len(short) <= 80 else short[:79] + "…"
    return f"bishop: {ref} {stage} — {short}"


def next_step(stage: str, ref: str, cloud: bool = False) -> str:
    if stage == "review_needed":
        return "Review and merge the PR. bishop then releases it and closes the issue."
    if stage == "done":
        return "Nothing to do."
    if cloud:
        retry = "add the label `bishop:retry` to continue from the last step"
        fresh = f"start the cloud workflow with the input `clean` set to `{ref}` for a new run"
        if stage == "failed":
            return f"Fix the cause, then {retry}."
        return f"Read this comment, then {retry}, or {fresh}."
    if stage == "failed":
        return f"Fix the cause, then run: bishop run {ref} --retry"
    return f"Read the issue comment, then run: bishop run {ref} --retry or --fresh"


def pr_links(owner: str, prs: dict[str, int]) -> list[str]:
    return [f"[{repo}#{pr}](https://github.com/{owner}/{repo}/pull/{pr})" for repo, pr in prs.items()]


def pr_line(owner: str, prs: dict[str, int], why_none: str = "") -> str:
    links = pr_links(owner, prs)
    if links:
        return "**PR:** " + " · ".join(links)
    return f"**PR:** none yet ({why_none})" if why_none else "**PR:** none yet"


def _fence(text: str) -> str:
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}\n{text}\n{ticks}"


def render_body(
    *, now: datetime, ref: str, issue_url: str, prs: list[str], why: str, detail: str,
    run_folder: str, cost: float, next: str, links: list[str] | None = None, text: str = "",
    where: str = "",
) -> str:
    place = f"{ref} · {issue_url}" if issue_url else ref
    if where:
        place += f" · {where}"
    if prs:
        place += " · PRs: " + ", ".join(prs)
    lines = [
        f"**When:** {now:%Y-%m-%d %H:%M %Z}".rstrip(),
        f"**Where:** {place}",
        f"**Why:** {why}",
    ]
    if links:
        lines.append("**Links:** " + " · ".join(links))
    if text.strip():
        lines += ["", "<details><summary>Full text</summary>", "", _fence(text.strip()), "", "</details>"]
    if detail.strip():
        lines += ["", "**Details:**", "", _fence(detail.strip())]
    lines += [
        "",
        f"**Run folder:** `{run_folder}`" if run_folder else "**Run folder:** none",
        f"**Cost:** ${cost:.2f}",
        f"**Next step:** {next}",
    ]
    return "\n".join(lines) + "\n"


def send(
    cfg: Config, event: str, title: str, body: str, log=None, now: datetime | None = None, ref: str = ""
) -> bool:
    log = log or (lambda msg: None)
    now = now or datetime.now().astimezone()
    note = cfg.notify
    key_title = title
    title = redact(title)
    body = redact(body)
    if note.detail == "minimal":
        title = f"bishop: {event} {ref}".rstrip()
        body = (
            f"**Event:** {event}\n**Run:** {ref or 'factory'}\n\n"
            "The details are in the run state and the issue comment, not in this alert.\n"
        )
    try:
        if event not in note.on:
            return False
        if not note.github_repo and not note.command:
            return False
        with _lock:
            if already_sent(cfg.workdir, event, key_title, now):
                return False
            cfg.workdir.mkdir(parents=True, exist_ok=True)
            sent = False
            if note.github_repo:
                proc = shell.run([
                    "gh", "workflow", "run", note.workflow, "-R", note.github_repo,
                    "-f", f"title={title}", "-f", f"body={body[:MAX_BODY]}",
                    "-f", f"assignee={note.assignee}", "-f", f"labels=bishop-alert,{event}",
                ], check=False)
                sent = proc.returncode == 0
                if not sent:
                    log(f"notify failed: {(proc.stderr or proc.stdout or '').strip()[:200]}")
            if note.command:
                env = envmod.gate_env(cfg.agent.keep_env, cfg.workdir, {"BISHOP_NOTIFY_TITLE": title, "BISHOP_NOTIFY_BODY": body})
                proc = shell.run(["bash", "-c", note.command], input=body, env=env, check=False, timeout=60)
                sent = sent or proc.returncode == 0
                if proc.returncode != 0:
                    log(f"notify command failed: {(proc.stderr or '').strip()[:200]}")
            if sent:
                _record(cfg.workdir, event, key_title, now)
            return sent
    except Exception as exc:
        log(f"notify error: {exc}")
        return False
