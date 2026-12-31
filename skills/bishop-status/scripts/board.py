#!/usr/bin/env python3
"""Print the open PRs and the state of every bishop run, read from GitHub. Reads only."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from bishop.config import load_config  # noqa: E402
from bishop.redact import redact  # noqa: E402
from bishop.triage import dependency_refs  # noqa: E402

WORKFLOW = "bishop-cloud.yml"
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
STATE_RE = re.compile(r"<!-- bishop:state (.*?) -->", re.S)
PAUSED_RE = re.compile(r"\*\*bishop paused:\*\*\s*(.+)")
APPROVALS = {
    "bishop:push-approved": "the push is approved",
    "bishop:findings-accepted": "the open review findings are accepted",
    "bishop:retry": "marked to continue",
    "bishop:approve": "the usage limit is overridden",
}
GROUPS = [
    ("bishop:needs-human", "Needs a person"),
    ("bishop:failed", "Failed"),
    ("bishop:ready", "Ready to merge"),
    ("bishop:spec-review", "Waits for a spec review"),
    ("bishop:paused", "Paused"),
    ("bishop:in-progress", "Running"),
]
ORDER = ["Running", "Paused", "Needs a person", "Failed", "Ready to merge", "Waits for a spec review", "Queued"]
BAD = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}
MAX_REASON = 400


def api(path: str):
    done = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise RuntimeError(redact((done.stderr or done.stdout).strip().splitlines()[-1] if done.stderr or done.stdout
                                  else "gh failed"))
    return json.loads(done.stdout)


def pages(path: str) -> list:
    items, page = [], 1
    sep = "&" if "?" in path else "?"
    while True:
        batch = api(f"{path}{sep}per_page=100&page={page}")
        items += batch
        if len(batch) < 100:
            return items
        page += 1


def one_line(text: str) -> str:
    text = " ".join(redact(str(text or "")).replace("|", "/").split())
    return text if len(text) <= MAX_REASON else text[:MAX_REASON - 1] + "…"


def trusted_comments(comments: list[dict]) -> list[str]:
    return [c.get("body") or "" for c in comments if c.get("author_association") in TRUSTED]


def run_state(bodies: list[str]) -> dict:
    for body in reversed(bodies):
        match = STATE_RE.search(body)
        if not match:
            continue
        try:
            state = json.loads(match.group(1))
        except ValueError:
            continue
        if isinstance(state, dict):
            return state
    return {}


def pause_reason(bodies: list[str]) -> str:
    for body in reversed(bodies):
        if match := PAUSED_RE.search(body):
            return match.group(1).rstrip(".")
    return ""


def last_note(state: dict) -> str:
    history = state.get("history") or []
    return next((e["note"] for e in reversed(history) if isinstance(e, dict) and e.get("note")), "")


def group_of(labels: list[str], trigger: str) -> str:
    for label, group in GROUPS:
        if label in labels:
            return group
    return "Queued" if trigger in labels else ""


def reason(group: str, state: dict, bodies: list[str], blockers: list[str], watcher_active: bool) -> str:
    if group == "Running":
        return f"step `{state.get('node') or 'start'}`, stage `{state.get('stage') or 'new'}`"
    if group == "Paused":
        return pause_reason(bodies) or last_note(state) or "no reason in the comments"
    if group == "Ready to merge":
        held = state.get("held_files") or []
        return "a person must merge the PR" + (f"; review these files: {', '.join(held)}" if held else "")
    if group == "Waits for a spec review":
        return "a person must approve the specification"
    if group == "Queued":
        if blockers:
            return "blocked by " + ", ".join(blockers)
        return "waits for its turn" if watcher_active else "no cloud watcher is active"
    return state.get("stop_text") or last_note(state) or "no reason in the comments"


def open_blockers(body: str, owner: str, repo: str) -> list[str]:
    found = []
    for ref in dependency_refs(body or ""):
        name, number = ref.split("#")
        full = name or f"{owner}/{repo}"
        try:
            if api(f"repos/{full}/issues/{number}")["state"] == "open":
                found.append(f"{full.split('/')[1]}#{number}")
        except RuntimeError:
            found.append(f"{full.split('/')[1]}#{number} (state not readable)")
    return found


def read_run(owner: str, repo: str, issue: dict, trigger: str, watcher_active: bool) -> dict | None:
    labels = [label["name"] for label in issue["labels"]]
    group = group_of(labels, trigger)
    if not group:
        return None
    bodies = trusted_comments(pages(f"repos/{owner}/{repo}/issues/{issue['number']}/comments"))
    state = run_state(bodies)
    blockers = open_blockers(issue.get("body"), owner, repo) if group == "Queued" else []
    why = one_line(reason(group, state, bodies, blockers, watcher_active))
    notes = [text for label, text in APPROVALS.items() if label in labels]
    if notes:
        why += f" ({', '.join(notes)}; bishop did not take it yet)"
    return {
        "group": group, "ref": f"{repo}#{issue['number']}", "url": issue["html_url"],
        "title": one_line(issue["title"]), "why": why, "cost": float(state.get("cost_usd") or 0),
    }


def checks_text(runs: list[dict]) -> str:
    if not runs:
        return "no checks"
    failed = sorted({r["name"] for r in runs if r.get("conclusion") in BAD})
    if failed:
        return "failed: " + ", ".join(failed)
    open_runs = [r for r in runs if r["status"] != "completed"]
    return f"{len(open_runs)} of {len(runs)} checks run" if open_runs else "all checks passed"


def read_pr(owner: str, repo: str, issue: dict) -> dict:
    pr = api(f"repos/{owner}/{repo}/pulls/{issue['number']}")
    runs = api(f"repos/{owner}/{repo}/commits/{pr['head']['sha']}/check-runs?per_page=100")["check_runs"]
    status = "draft" if pr["draft"] else "ready for review"
    if pr.get("mergeable_state") == "dirty":
        status += ", conflict"
    return {
        "ref": f"{repo}#{pr['number']}", "url": pr["html_url"], "title": one_line(pr["title"]),
        "base": pr["base"]["ref"], "status": status, "checks": checks_text(runs),
    }


def read_watcher(cloud_repo: str) -> tuple[bool, str]:
    runs = api(f"repos/{cloud_repo}/actions/workflows/{WORKFLOW}/runs?per_page=10")["workflow_runs"]
    active = next((r for r in runs if r["status"] == "in_progress"), None)
    if active:
        return True, f"active since {active['run_started_at'][:16].replace('T', ' ')} UTC ([run]({active['html_url']}))"
    waiting = next((r for r in runs if r["status"] != "completed"), None)
    if waiting:
        return False, f"a run waits for a machine ([run]({waiting['html_url']}))"
    if not runs:
        return False, "no run found"
    last = runs[0]
    return False, f"not active; the last run ended with `{last['conclusion']}` ([run]({last['html_url']}))"


def attempt(errors: list[str], what: str, call, *args):
    try:
        return call(*args)
    except (RuntimeError, subprocess.SubprocessError, OSError, KeyError, ValueError) as exc:
        errors.append(f"{what}: {one_line(exc)}")
        return None


def collect(repos: list[tuple[str, str]], trigger: str, cloud_repo: str) -> dict:
    errors: list[str] = []
    active, watcher = attempt(errors, "cloud watcher", read_watcher, cloud_repo) or (False, "not readable")
    with ThreadPoolExecutor(8) as pool:
        listed = list(pool.map(
            lambda r: attempt(errors, r[1], pages, f"repos/{r[0]}/{r[1]}/issues?state=open") or [], repos))
        prs, issues = [], []
        for (owner, repo), items in zip(repos, listed):
            for item in items:
                (prs if "pull_request" in item else issues).append((owner, repo, item))
        pr_rows = list(pool.map(
            lambda p: attempt(errors, f"{p[1]}#{p[2]['number']}", read_pr, *p), prs))
        run_rows = list(pool.map(
            lambda i: attempt(errors, f"{i[1]}#{i[2]['number']}", read_run, *i, trigger, active), issues))
    return {
        "watcher": watcher, "prs": [r for r in pr_rows if r], "runs": [r for r in run_rows if r],
        "errors": errors, "repos": len(repos),
    }


def render(data: dict, now: datetime) -> str:
    lines = [f"# bishop status, {now:%Y-%m-%d %H:%M} UTC", "", f"**Cloud watcher:** {data['watcher']}", ""]
    lines += [f"## Open PRs ({len(data['prs'])})", ""]
    if data["prs"]:
        lines += ["| PR | Title | Into | Status | Checks |", "|---|---|---|---|---|"]
        lines += [f"| [{p['ref']}]({p['url']}) | {p['title']} | `{p['base']}` | {p['status']} | {p['checks']} |"
                  for p in data["prs"]]
    else:
        lines.append("None.")
    for group in ORDER:
        rows = [r for r in data["runs"] if r["group"] == group]
        if not rows and group not in ("Running", "Paused"):
            continue
        lines += ["", f"## {group} ({len(rows)})", ""]
        if not rows:
            lines.append("None.")
        for row in rows:
            cost = f" Cost: ${row['cost']:.2f}." if row["cost"] else ""
            lines.append(f"- [{row['ref']}]({row['url']}) {row['title']}\n  - **Why:** {row['why']}.{cost}")
    if data["errors"]:
        lines += ["", "## Not readable", ""] + [f"- {e}" for e in data["errors"]]
    lines += ["", f"Source: the GitHub API, {data['repos']} repositories."]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=os.environ.get("BISHOP_CONFIG") or None)
    parser.add_argument("--cloud-repo", help="OWNER/REPO that holds the cloud workflow")
    args = parser.parse_args(argv)
    if args.config is None:
        print("board: give --config <file> or set BISHOP_CONFIG", file=sys.stderr)
        return 2
    cfg = load_config(args.config)
    repos = [(p.owner, r) for p in cfg.projects for r in p.repos]
    cloud_repo = args.cloud_repo or cfg.notify.github_repo or cfg.improve.harness_repo or "lstbob/bishop"
    harness = tuple(cloud_repo.split("/"))
    if harness not in repos:
        repos.append(harness)
    data = collect(repos, cfg.trigger_label, cloud_repo)
    print(render(data, datetime.now(timezone.utc)))
    return 1 if data["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
