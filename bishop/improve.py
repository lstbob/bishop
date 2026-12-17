"""Self-improvement: find repeated failures and open a fix pull request."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from bishop import agent, gates, gh, gitops, guards, ledger, notify, prompts, shell, state, usage
from bishop import env as envmod

FAILURES = "failures.jsonl"
IMPROVEMENTS = "improvements.json"
FOOTER = "🤖 Generated with [Claude Code](https://claude.com/claude-code) · bishop improve"
SKIP_NOTES = (state.STOPPED_BY_USER,)
_lock = threading.Lock()

DIAGNOSE_SCHEMA = {
    "type": "object",
    "required": ["decision", "reason", "target_repo", "title", "cause", "plan", "files"],
    "properties": {
        "decision": {"type": "string", "enum": ["fix", "no_fix"]},
        "reason": {"type": "string"},
        "target_repo": {"type": "string"},
        "title": {"type": "string"},
        "cause": {"type": "string"},
        "plan": {"type": "string"},
        "files": {"type": "array", "items": {"type": "string"}},
    },
}


def normalize(text: str, workdir: str) -> str:
    if workdir:
        text = text.replace(workdir, "<workdir>")
    text = re.sub(r"[\w.-]+/[\w.-]+#\d+", "<ref>", text)
    text = re.sub(r"#\d+", "#<n>", text)
    text = re.sub(r"\b[0-9a-f]{7,40}\b", "<sha>", text)
    text = re.sub(r"\d+", "0", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def key_line(detail: str) -> str:
    for line in detail.splitlines():
        if gates.FAILURE_LINE.search(line):
            return line.strip()
    return ""


def signature(node: str, reason: str, detail: str, workdir: str) -> str:
    text = f"{node}\n{normalize(reason, workdir)}\n{normalize(key_line(detail), workdir)}"
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def record_stop(
    workdir: Path, st, stage: str, reason: str, run_folder: Path, now: datetime, detail: str = "",
) -> bool:
    if stage not in ("needs_human", "failed") or reason in SKIP_NOTES or reason.startswith(state.PAUSED_PREFIX):
        return False
    detail = detail or st.detail
    if not detail:
        for gate in reversed(st.gates):
            if gate.get("code") not in (0, None):
                detail = gate.get("tail", "")
                break
    entry = {
        "at": now.isoformat(timespec="seconds"),
        "ref": f"{st.owner}/{st.repo}#{st.number}",
        "stage": stage,
        "node": st.node or "",
        "reason": reason[:500],
        "excerpt": shell.tail(detail, 40),
        "run_folder": str(run_folder),
        "sig": signature(st.node or "", reason, detail, str(workdir)),
    }
    with _lock:
        workdir.mkdir(parents=True, exist_ok=True)
        with (workdir / FAILURES).open("a") as handle:
            handle.write(json.dumps(entry) + "\n")
    return True


def load_failures(workdir: Path) -> list[dict]:
    path = workdir / FAILURES
    if not path.is_file():
        return []
    with _lock:
        lines = path.read_text().splitlines()
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and "sig" in entry and "at" in entry:
            entries.append(entry)
    return entries


@dataclass
class Group:
    sig: str
    entries: list[dict]

    @property
    def refs(self) -> list[str]:
        return sorted({e.get("ref", "") for e in self.entries})

    @property
    def reason(self) -> str:
        return self.entries[-1].get("reason", "")


def _when(text: str) -> datetime:
    when = datetime.fromisoformat(text)
    return when.astimezone() if when.tzinfo is None else when


def groups(
    workdir: Path, now: datetime, window_days: int, since: dict[str, str] | None = None,
) -> list[Group]:
    cutoff = now - timedelta(days=window_days)
    since = since or {}
    found: dict[str, Group] = {}
    for entry in load_failures(workdir):
        try:
            at = _when(entry["at"])
            if at < cutoff:
                continue
            if entry["sig"] in since and not at > _when(since[entry["sig"]]):
                continue
        except (ValueError, TypeError):
            continue
        found.setdefault(entry["sig"], Group(entry["sig"], [])).entries.append(entry)
    return sorted(found.values(), key=lambda g: len(g.entries), reverse=True)


def load_improvements(workdir: Path) -> dict:
    try:
        data = json.loads((workdir / IMPROVEMENTS).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_improvements(workdir: Path, data: dict) -> None:
    with _lock:
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / IMPROVEMENTS).write_text(json.dumps(data, indent=2, sort_keys=True))


def due(cfg, now: datetime) -> list[Group]:
    imp = cfg.improve
    records = load_improvements(cfg.workdir)
    since = {
        sig: rec["updated_at"] for sig, rec in records.items()
        if rec.get("status") in ("merged", "closed", "failed") and rec.get("updated_at")
    }
    cutoff = now - timedelta(days=imp.window_days)
    result = []
    for group in groups(cfg.workdir, now, imp.window_days, since):
        rec = records.get(group.sig, {})
        if rec.get("status") == "open":
            continue
        if rec.get("status") == "no_fix" and _when(rec["updated_at"]) >= cutoff:
            continue
        if rec.get("attempts", 0) >= imp.max_attempts:
            continue
        if len(group.entries) >= imp.min_count and len(group.refs) >= imp.min_refs:
            result.append(group)
    return result


def render_entries(group: Group) -> str:
    blocks = []
    for e in group.entries:
        block = (
            f"### {e.get('at', '')} · {e.get('ref', '')} · {e.get('stage', '')} at `{e.get('node', '')}`\n"
            f"Reason: {e.get('reason', '')}\n"
            f"Run folder: `{e.get('run_folder', '')}`"
        )
        if e.get("excerpt"):
            block += "\n\n" + prompts.untrusted("failure-excerpt", e["excerpt"])
        blocks.append(block)
    return "\n\n".join(blocks)


def _evidence_table(group: Group) -> str:
    rows = ["| When | Issue | Stage | Reason |", "| --- | --- | --- | --- |"]
    for e in group.entries:
        reason = e.get("reason", "").replace("\n", " ").replace("|", "\\|")[:120]
        rows.append(f"| {e.get('at', '')} | {e.get('ref', '')} | {e.get('stage', '')} | {reason} |")
    return "\n".join(rows)


def _call(
    factory, *, role: str, model: str, prompt: str, schema: dict, cwd: Path, add_dirs: list[Path],
    read_only: bool, log_path: Path, sig: str,
) -> agent.AgentResult:
    cfg = factory.cfg
    result = agent.call(
        cfg=cfg, role=role, model=model, prompt=prompt, schema=schema, cwd=cwd, add_dirs=add_dirs,
        read_only=read_only, log_path=log_path, timeout=cfg.limits.stage_timeout_sec,
    )
    if result.usage:
        usage.save_snapshot(cfg.workdir, result.usage)
    ledger.append(cfg.workdir, {
        "at": datetime.now().isoformat(timespec="seconds"), "ref": f"improve:{sig[:8]}",
        "role": role, "model": model, "cost_usd": result.cost_usd,
    })
    return result


def _record(workdir: Path, sig: str, now: datetime, **fields) -> dict:
    data = load_improvements(workdir)
    rec = data.setdefault(sig, {})
    rec.update(fields)
    rec["updated_at"] = now.isoformat(timespec="seconds")
    save_improvements(workdir, data)
    return rec


def _candidates(factory, group: Group) -> list[str]:
    cfg = factory.cfg
    result = [cfg.improve.harness_repo]
    owner, repo, _ = gh.parse_ref(group.entries[0]["ref"], None)
    try:
        project = cfg.project_for(owner, repo)
    except KeyError:
        project = None
    if project:
        for name in project.repos:
            full = f"{project.owner}/{name}"
            if full not in result:
                result.append(full)
    return result


def _targets(candidates: list[str], group: Group) -> list[str]:
    sources = {gh.parse_ref(e["ref"], None)[:2] for e in group.entries}
    if all(gh.repo_visibility(o, r) == "PUBLIC" for o, r in sources):
        return list(candidates)
    return [c for c in candidates if gh.repo_visibility(*c.split("/", 1)) != "PUBLIC"]


def _secret_check(wt: Path, log) -> list[str]:
    shell.run(["git", "-C", str(wt), "add", "-A"])
    diff = shell.run(["git", "-C", str(wt), "diff", "--cached"]).stdout
    if not guards.gitleaks_available():
        log("improve: gitleaks is not installed; only the built-in secret patterns ran")
    return guards.secret_hits(diff) + guards.gitleaks_hits(wt)


def _base_branch(mirror: Path) -> str:
    if gitops.remote_branch_exists(mirror, "develop"):
        return "develop"
    return "main" if gitops.remote_branch_exists(mirror, "main") else "master"


def run_one(factory, group: Group, now: datetime | None = None) -> dict | None:
    cfg = factory.cfg
    imp = cfg.improve
    now = now or factory.now()
    log = factory._log_plain
    gate = factory.usage_gate()
    if gate.status == "paused" or factory.daily_budget_used():
        log("improve: skipped, bishop is paused or the daily budget is used")
        return None
    base = cfg.workdir / "improve" / group.sig
    (base / "logs").mkdir(parents=True, exist_ok=True)
    prev = load_improvements(cfg.workdir).get(group.sig, {})
    attempts = prev.get("attempts", 0)

    candidates = _candidates(factory, group)
    targets = _targets(candidates, group)
    if not targets:
        log(f"improve {group.sig[:8]}: no fix — no target repository has a matching visibility")
        return _record(
            cfg.workdir, group.sig, now, status="no_fix",
            reason="no target repository has a matching visibility", attempts=attempts,
        )
    mirrors = {c: gitops.ensure_mirror(cfg.workdir, *c.split("/", 1)) for c in candidates}
    run_dirs: list[Path] = []
    for e in group.entries:
        folder = e.get("run_folder")
        if folder and Path(folder).is_dir() and Path(folder) not in run_dirs:
            run_dirs.append(Path(folder))

    text = prompts.render(
        "improve-diagnose", count=str(len(group.entries)), ref_count=str(len(group.refs)),
        window_days=str(imp.window_days), signature=group.sig, entries=render_entries(group),
        harness_repo=imp.harness_repo, harness_dir=str(mirrors[imp.harness_repo]),
        repo_dirs="\n".join(f"- {c}: `{mirrors[c]}`" for c in candidates),
        candidates=", ".join(targets),
    )
    result = _call(
        factory, role="improve", model=imp.model, prompt=text, schema=DIAGNOSE_SCHEMA,
        cwd=mirrors[imp.harness_repo], add_dirs=[*mirrors.values(), *run_dirs], read_only=True,
        log_path=base / "logs" / "diagnose.json", sig=group.sig,
    )
    d = result.data
    cost = result.cost_usd
    if d["decision"] != "fix" or d["target_repo"] not in targets:
        log(f"improve {group.sig[:8]}: no fix — {d.get('reason', '')}")
        return _record(cfg.workdir, group.sig, now, status="no_fix", reason=d.get("reason", ""), attempts=attempts)

    owner, repo = d["target_repo"].split("/", 1)
    gh.ensure_labels(owner, repo, {"bishop:improve": gh.BISHOP_LABELS["bishop:improve"]})
    title = d["title"].strip()
    issue_body = "\n\n".join([
        f"The same failure stopped {len(group.entries)} bishop runs in {len(group.refs)} issues.",
        "## Cause\n\n" + d["cause"],
        "## Plan\n\n" + d["plan"],
        "## Evidence\n\n" + _evidence_table(group),
        FOOTER,
    ])
    url = gh.create_issue(owner, repo, f"[bishop-improve] {title}", issue_body, ["bishop:improve"])
    number = int(url.rstrip("/").rsplit("/", 1)[-1])
    _record(
        cfg.workdir, group.sig, now, status="failed", reason="interrupted before the pull request",
        repo=d["target_repo"], issue=number, attempts=attempts + 1,
    )

    mirror = mirrors[d["target_repo"]]
    base_branch = _base_branch(mirror)
    branch = f"bugfix/{number}-{gitops.slugify(title)}"
    wt = base / repo
    if wt.exists():
        gitops.remove_worktree(mirror, wt)
    gitops.add_worktree(mirror, wt, branch, base_branch)

    fix_prompt = prompts.render(
        "improve-fix", target_repo=d["target_repo"], issue=str(number), title=title, cause=d["cause"],
        plan=d["plan"], files=", ".join(d.get("files", [])) or "not known", entries=render_entries(group),
    )

    def fix(log_name: str, suffix: str = "") -> dict:
        nonlocal cost
        res = _call(
            factory, role="improve-fix", model=imp.fix_model, prompt=fix_prompt + suffix,
            schema=agent.IMPL_SCHEMA, cwd=wt, add_dirs=[base, *run_dirs], read_only=False,
            log_path=base / "logs" / f"{log_name}.json", sig=group.sig,
        )
        cost += res.cost_usd
        return res.data

    def give_up(why: str) -> dict:
        gh.comment(owner, repo, number, f"**bishop improve stopped:** {why}\n\nRun folder: `{base}`")
        log(f"improve {group.sig[:8]}: {why}")
        return _record(
            cfg.workdir, group.sig, now, status="failed", reason=why, repo=d["target_repo"],
            issue=number, attempts=attempts + 1,
        )

    data = fix("fix-1")
    if data["status"] != "done" or not gitops.has_changes(wt):
        return give_up("the fix agent made no change: " + data.get("summary", ""))

    shell.run(["git", "-C", str(wt), "add", "-A"])
    numstat = shell.run(["git", "-C", str(wt), "diff", "--cached", "--numstat"]).stdout
    changed = 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            changed += int(parts[0]) + int(parts[1])
    if changed > imp.max_diff_lines:
        return give_up(f"the change has {changed} lines, above the limit of {imp.max_diff_lines}")
    if _secret_check(wt, log):
        return give_up("a secret was found in the change")

    cmds = imp.verify.get(d["target_repo"], [])

    def run_verify() -> tuple[bool, str]:
        for cmd in cmds:
            code, out = shell.run_shell(
                cmd, wt, cfg.limits.verify_timeout_sec, base=envmod.gate_env(cfg.agent.keep_env, cfg.workdir),
            )
            if code != 0:
                return False, f"`{cmd}` failed:\n\n" + prompts.untrusted("verify-output", shell.tail(out, 60))
        return True, ""

    if cmds:
        ok, failure = run_verify()
        if not ok:
            data = fix(
                "fix-2",
                "\n\n## Verification failed\n\n" + failure
                + "\n\nFix the cause in the code. Do not weaken the test.",
            )
            ok, failure = run_verify()
            if not ok:
                return give_up("verification still fails: " + failure[:1500])

    if _secret_check(wt, log):
        return give_up("a secret was found in the change")
    gitops.commit_all(wt, data["commit_subject"], data["summary"], cfg.commit_trailer)
    gitops.push(wt, branch)

    verify_text = (
        "\n".join(f"- `{c}`: passed" for c in cmds) if cmds
        else "Not verified by bishop: `improve.verify` has no command for this repository. CI verifies the change."
    )
    pr_body = "\n\n".join([
        f"Closes #{number}.",
        data["pr_body"],
        "## Repeated failure\n\n" + _evidence_table(group),
        "## Verification\n\n" + verify_text,
        "bishop opened this pull request to stop a repeated failure. bishop does not merge it. "
        "Review it and merge it by hand.",
        FOOTER,
    ])
    pr = gh.create_pr(owner, repo, branch, base_branch, f"[bishop-improve] {title}", pr_body, draft=not cmds)
    gh.edit_labels(owner, repo, pr, ["bishop:improve"], [])
    pr_url = f"https://github.com/{owner}/{repo}/pull/{pr}"

    rec = _record(
        cfg.workdir, group.sig, now, status="open", repo=d["target_repo"], issue=number, pr=pr,
        url=pr_url, branch=branch, title=title, reason=group.reason, attempts=attempts + 1,
    )
    notify.send(
        cfg, "improve_pr", f"bishop improve: PR {d['target_repo']}#{pr} — {title}",
        notify.render_body(
            now=now, ref=f"{d['target_repo']}#{pr}", issue_url=pr_url, prs=[],
            why=f"The same failure stopped {len(group.entries)} runs in {len(group.refs)} issues: {group.reason}",
            detail=d["cause"], run_folder=str(base), cost=cost,
            next="Review the pull request and merge it by hand. bishop does not merge it.",
        ),
        log, now, ref=f"{d['target_repo']}#{pr}",
    )
    log(f"improve {group.sig[:8]}: opened {pr_url}")
    return rec


def check_prs(factory, now: datetime | None = None) -> None:
    cfg = factory.cfg
    now = now or factory.now()
    for sig, rec in list(load_improvements(cfg.workdir).items()):
        if rec.get("status") != "open":
            continue
        owner, repo = rec["repo"].split("/", 1)
        try:
            state = gh.pr_state(owner, repo, rec["pr"])
        except Exception as exc:
            factory._log_plain(f"improve {sig[:8]}: pr state failed: {exc}")
            continue
        if state == "MERGED":
            _record(cfg.workdir, sig, now, status="merged")
            notify.send(
                cfg, "improve_merged", f"bishop improve: merged {rec['repo']}#{rec['pr']} — {rec.get('title', '')}",
                notify.render_body(
                    now=now, ref=f"{rec['repo']}#{rec['pr']}", issue_url=rec.get("url", ""), prs=[],
                    why="The fix for a repeated failure is merged.", detail="",
                    run_folder=str(cfg.workdir / "improve" / sig), cost=0.0,
                    next="If the change is in the harness repository, update the bishop checkout and restart bishop-watch.",
                ),
                factory._log_plain, now, ref=f"{rec['repo']}#{rec['pr']}",
            )
        elif state == "CLOSED":
            _record(cfg.workdir, sig, now, status="closed")
        else:
            continue
        wt = cfg.workdir / "improve" / sig / repo
        if wt.exists():
            gitops.remove_worktree(gitops.mirror_path(cfg.workdir, owner, repo), wt)


def tick(factory) -> None:
    if not factory.cfg.improve.enabled:
        return
    try:
        check_prs(factory)
        found = due(factory.cfg, factory.now())
        if found:
            run_one(factory, found[0])
    except agent.UsageLimit as exc:
        factory._log_plain(f"improve: usage limit, next try later ({exc})")
    except Exception as exc:
        factory._log_plain(f"improve failed: {type(exc).__name__}: {shell.tail(str(exc), 5)}")
