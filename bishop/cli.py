"""Command line interface."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

import bishop.env as envmod
from bishop import detect, gh, gitops, improve, initcmd, ledger, pipeline, proposals, speclint, state, stages, tokencheck, usage
from bishop.config import Config, load_config
from bishop.shell import CommandError, run


COMPLEXITIES = ["simple", "medium", "complex"]
UNTIL = ["specified", "tests_written", "implemented", "gated", "reviewed"]


def _default_owner(cfg: Config) -> str | None:
    owners = {p.owner for p in cfg.projects}
    return next(iter(owners)) if len(owners) == 1 else None


def _parse_refs(cfg: Config, refs: list[str]) -> list[tuple[str, str, int]]:
    default = _default_owner(cfg)
    return [gh.parse_ref(r, default) for r in refs]


def _table(rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def cmd_run(cfg: Config, args: argparse.Namespace) -> int:
    wide = tokencheck.too_wide()
    if wide:
        print("bishop: GITHUB_PACKAGES_TOKEN has more scopes than read:packages: " + ", ".join(wide), file=sys.stderr)
        return 2
    refs = _parse_refs(cfg, args.refs)
    factory = pipeline.Factory(cfg)
    if len(refs) == 1:
        results = [factory.run_issue(
            *refs[0], fresh=args.fresh, complexity=args.complexity, until=args.until,
            retry=args.retry,
        )]
    else:
        results = factory.run_many(
            refs, fresh=args.fresh, complexity=args.complexity, until=args.until,
            retry=args.retry,
        )
    results = _wait_for_limits(factory, refs, results, args)
    rows = [["ref", "stage", "pr", "cost"]]
    ok = True
    for (owner, repo, number), st in zip(refs, results):
        stage = st.stage if st else "error"
        ok = ok and stage == "done"
        rows.append([
            f"{owner}/{repo}#{number}", stage,
            f"#{st.pr}" if st and st.pr else "-", f"${st.cost_usd:.2f}" if st else "-",
        ])
    print(_table(rows))
    return 0 if ok else 1


MAX_LIMIT_WAITS = 3


def _wait_for_limits(factory, refs, results, args, sleep=time.sleep) -> list:
    for _ in range(MAX_LIMIT_WAITS):
        if args.no_wait:
            break
        idx = [
            i for i, st in enumerate(results)
            if st and st.stage == "waiting" and state.resume_time(st)
        ]
        if not idx:
            break
        until = min(state.resume_time(results[i]) for i in idx)
        print(f"usage limit: waiting until {until:%H:%M}", flush=True)
        sleep(max(0.0, (until - factory.now()).total_seconds()))
        again = factory.run_many(
            [refs[i] for i in idx], complexity=args.complexity, until=args.until,
        )
        for i, result in zip(idx, again):
            results[i] = result
    return results


def cmd_watch(cfg: Config, args: argparse.Namespace) -> int:
    wide = tokencheck.too_wide()
    if wide:
        print("bishop: GITHUB_PACKAGES_TOKEN has more scopes than read:packages: " + ", ".join(wide), file=sys.stderr)
        return 2
    ok = pipeline.Factory(cfg).watch(
        args.interval, args.once, args.complexity, args.reset_circuit, args.for_minutes,
    )
    return 0 if ok else 3


def _group_table(cfg: Config, found: list) -> str:
    records = improve.load_improvements(cfg.workdir)
    rows = [["SIG", "COUNT", "ISSUES", "NODE", "IMPROVE", "REASON"]]
    for g in found:
        rows.append([
            g.sig[:10], str(len(g.entries)), str(len(g.refs)), g.entries[-1].get("node", ""),
            records.get(g.sig, {}).get("status", "-"), g.reason[:60],
        ])
    return _table(rows)


def cmd_failures(cfg: Config, args: argparse.Namespace) -> int:
    found = improve.groups(cfg.workdir, datetime.now().astimezone(), cfg.improve.window_days)
    if not found:
        print(f"no failures in the last {cfg.improve.window_days} days")
        return 0
    print(_group_table(cfg, found))
    return 0


def cmd_improve(cfg: Config, args: argparse.Namespace) -> int:
    if not cfg.improve.harness_repo:
        print("improve.harness_repo is not set")
        return 2
    now = datetime.now().astimezone()
    selected = improve.due(cfg, now)
    if args.sig:
        pool = improve.groups(cfg.workdir, now, cfg.improve.window_days) if args.force else selected
        selected = [g for g in pool if g.sig.startswith(args.sig)]
        if not selected:
            print("no group matches")
            return 1
    if args.dry_run:
        print(_group_table(cfg, selected))
        return 0
    factory = pipeline.Factory(cfg)
    improve.check_prs(factory)
    record = improve.run_one(factory, selected[0]) if selected else None
    print(json.dumps(record, indent=2) if record else "nothing to do")
    return 0


def cmd_cost(cfg: Config, args: argparse.Namespace) -> int:
    summary = ledger.summary(cfg.workdir)
    print(f"today ${summary['today']:.2f}  total ${summary['total']:.2f}")
    if args.by:
        rows = [[
            r["key"], str(r["calls"]), f"${r['cost']:.2f}", f"{r['cache_write'] / 1000:.0f}",
            f"{r['cache_read'] / 1000:.0f}", f"{r['output'] / 1000:.0f}", str(r["turns"]),
        ] for r in ledger.breakdown(cfg.workdir, args.by)]
        header = [args.by, "calls", "cost", "cache write k", "cache read k", "output k", "turns"]
        print(_table([header] + rows))
        return 0
    top = sorted(summary["by_ref"].items(), key=lambda item: item[1], reverse=True)[:20]
    if top:
        print(_table([["ref", "cost"]] + [[ref, f"${cost:.2f}"] for ref, cost in top]))
    return 0


def cmd_notify_test(cfg: Config, args: argparse.Namespace) -> int:
    from bishop import notify
    now = datetime.now().astimezone()
    cfg.notify.on = sorted({*cfg.notify.on, "failed"})
    body = notify.render_body(
        now=now, ref="factory", issue_url="", prs=[], why="this is a test event",
        detail="", run_folder=str(cfg.workdir), cost=0.0, next="No action needed.",
    )
    title = f"bishop: test notification {now:%Y-%m-%d %H:%M:%S}"
    ok = notify.send(cfg, "failed", title, body, print, now)
    print("sent" if ok else "not sent: set [notify] github_repo or command")
    return 0 if ok else 1


def cmd_queue(cfg: Config, args: argparse.Namespace) -> int:
    for owner, repo, number in _parse_refs(cfg, args.refs):
        gh.edit_labels(owner, repo, number, [cfg.trigger_label], [])
        print(f"queued {owner}/{repo}#{number}")
    return 0


def _usage_line(cfg: Config) -> str:
    snap = usage.load_snapshot(cfg.workdir)
    if snap is None or not snap.windows:
        return "usage: no data"
    parts = ", ".join(f"{usage.label(w.name)} {round(w.utilization * 100)}%" for w in snap.windows)
    status = usage.read_pause(cfg.workdir).get("status") or "ok"
    return f"usage: {parts} — gate {status}"


def cmd_usage(cfg: Config, args: argparse.Namespace) -> int:
    if args.refresh:
        fresh = usage.probe(cfg.agent.claude_bin, cfg.workdir, log=lambda msg: print(msg, file=sys.stderr))
        if fresh is None:
            print("bishop: could not read the Claude usage", file=sys.stderr)
            return 1
        usage.save_snapshot(cfg.workdir, fresh)
    snap = usage.load_snapshot(cfg.workdir)
    for win in snap.windows if snap else []:
        reset = f" (resets {datetime.fromtimestamp(win.resets_at):%H:%M})" if win.resets_at else ""
        print(f"{usage.label(win.name)}: {round(win.utilization * 100)}%{reset}")
    limits = cfg.limits
    gate = usage.evaluate(cfg.workdir, snap, limits.usage_pause_at, limits.usage_warn_at, datetime.now().astimezone())
    print(f"gate: {gate.status} — {gate.reason}")
    return 0


def cmd_pause(cfg: Config, args: argparse.Namespace) -> int:
    usage.pause(cfg.workdir, datetime.now().astimezone())
    print("bishop paused: no new agent calls until `bishop approve`")
    return 0


def cmd_approve(cfg: Config, args: argparse.Namespace) -> int:
    until = usage.approve(cfg.workdir, datetime.now().astimezone())
    if until is None:
        print("bishop resumed: the manual pause is removed; the usage pause stays active")
    else:
        print(f"bishop approved until {until:%H:%M}")
    return 0


def _signal_agents(rd: Path) -> int:
    root = rd.resolve()
    count = 0
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cwd = Path(os.readlink(proc / "cwd"))
            cmdline = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            if "claude" in cmdline and (cwd == root or root in cwd.parents):
                os.kill(int(proc.name), signal.SIGTERM)
                count += 1
        except (OSError, ValueError):
            continue
    return count


def cmd_stop(cfg: Config, args: argparse.Namespace) -> int:
    (owner, repo, number), = _parse_refs(cfg, [args.ref])
    ref = f"{owner}/{repo}#{number}"
    rd = state.run_dir(cfg.workdir, owner, repo, number)
    rd.mkdir(parents=True, exist_ok=True)
    flag = rd / "stop-requested"
    flag.write_text(datetime.now().astimezone().isoformat(timespec="seconds"))
    stopped = _signal_agents(rd)
    print(f"stop requested for {ref} ({stopped} agent processes stopped)")
    if not state.acquire_lock(rd):
        return 0
    try:
        st = state.load(rd)
        if st is not None and st.stage not in state.TERMINAL:
            st.advance("needs_human", pipeline.STOPPED_BY_USER)
            pipeline.Factory(cfg)._finish_user_stop(st, rd)
            print(f"{ref} is now needs_human")
        else:
            flag.unlink(missing_ok=True)
    finally:
        state.release_lock(rd)
    return 0


def cmd_resume(cfg: Config, args: argparse.Namespace) -> int:
    (owner, repo, number), = _parse_refs(cfg, [args.ref])
    ok, text = pipeline.Factory(cfg).resume(owner, repo, number)
    print(text)
    return 0 if ok else 1


def _pr_cell(st: state.RunState) -> str:
    if st.prs:
        return ",".join(f"#{pr}" if repo == st.repo else f"{repo}#{pr}" for repo, pr in st.prs.items())
    return f"#{st.pr}" if st.pr else "-"


def cmd_status(cfg: Config, args: argparse.Namespace) -> int:
    print(_usage_line(cfg))
    states = state.list_all(cfg.workdir)
    if not states:
        print("no runs")
        return 0
    rows = [["issue", "stage", "pr", "rounds(review/ci)", "cost", "last note"]]
    for st in states:
        note = next((h.get("note", "") for h in reversed(st.history) if "note" in h), "")
        rows.append([
            f"{st.owner}/{st.repo}#{st.number}", st.stage,
            _pr_cell(st), f"{st.review_round}/{st.ci_round}",
            f"${st.cost_usd:.2f}", note[:80],
        ])
    print(_table(rows))
    return 0


def cmd_labels(cfg: Config, args: argparse.Namespace) -> int:
    for project in cfg.projects:
        for repo in project.repos:
            gh.ensure_labels(project.owner, repo, pipeline.LABELS)
            print(f"labels ensured in {project.owner}/{repo}")
    return 0


def cmd_clean(cfg: Config, args: argparse.Namespace) -> int:
    for owner, repo, number in _parse_refs(cfg, [args.ref]):
        project = cfg.project_for(owner, repo)
        pipeline.Factory(cfg)._remove_run(owner, repo, number, project)
        add = [cfg.trigger_label] if args.requeue else []
        gh.edit_labels(owner, repo, number, add, ["bishop:in-progress", "bishop:failed", "bishop:needs-human"])
        print(f"cleaned {owner}/{repo}#{number}" + (" and queued it again" if args.requeue else ""))
    return 0


def cmd_propose_tests(cfg: Config, args: argparse.Namespace) -> int:
    wanted = set(args.repo or [])
    for project in cfg.projects:
        if not project.proposals:
            print(f"{project.name}: no [[project.proposal]] in the configuration; skipped")
            continue
        for repo in project.repos:
            if wanted and repo not in wanted:
                continue
            root = gitops.mirror_path(cfg.workdir, project.owner, repo)
            try:
                gates = cfg.gates_for(project, repo, root if root.exists() else None)
            except ValueError:
                continue
            if not any(g.name == "unit" or g.name.endswith(":unit") for g in gates):
                continue
            try:
                _propose_tests_for(cfg, project, repo, args.apply)
            except Exception as exc:
                print(f"{project.owner}/{repo}: error: {exc}")
    return 0


def _propose_tests_for(cfg: Config, project, repo: str, apply: bool) -> None:
    owner = project.owner
    mirror = gitops.ensure_mirror(cfg.workdir, owner, repo)
    ref = f"origin/{project.default_branch}"
    files = run(["git", "-C", str(mirror), "ls-tree", "-r", "--name-only", ref]).stdout.splitlines()
    for proposal in project.proposals:
        if proposals.is_done(proposal, files):
            print(f"{owner}/{repo}: has files that match {proposal.done_glob}; skipped")
            continue
        existing = gh.search_open_issue(owner, repo, proposal.search)
        if existing:
            print(f"{owner}/{repo}: issue #{existing} already open; skipped")
            continue
        if not apply:
            print(f"{owner}/{repo}: would create '{proposal.title}'")
            continue
        body = proposals.render_body(proposal, repo, files)
        print(gh.create_issue(owner, repo, proposal.title, body, [cfg.trigger_label]))


def cmd_spec(cfg: Config, args: argparse.Namespace) -> int:
    (owner, repo, number), = _parse_refs(cfg, [args.ref])
    st = pipeline.Factory(cfg).run_issue(owner, repo, number, spec_only=True)
    if st.stage in ("specified", "waiting") or st.plan:
        spec = st.plan
        reqs, features = spec.get("requirements", []), spec.get("features", [])
        print(speclint.render_requirements(reqs))
        print()
        print(speclint.render_features(features))
        print()
        print(speclint.render_traceability(speclint.traceability(reqs, features)))
    return 0 if st.stage not in ("failed", "needs_human") else 1


def cmd_graph(cfg: Config, args: argparse.Namespace) -> int:
    project = next((p for p in cfg.projects if p.name == args.project), None) if args.project else cfg.projects[0]
    if project is None:
        raise ValueError(f"no project named {args.project}")
    g = stages.default_graph(project)
    print(g.to_mermaid() if args.format == "mermaid" else g.to_text())
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    try:
        workdir = load_config(args.config).workdir
    except (FileNotFoundError, ValueError):
        workdir = Path("~/.bishop").expanduser()
    refs = [r.split("/", 1) for r in args.repos]
    if any(len(r) != 2 for r in refs):
        raise ValueError("init needs OWNER/REPO arguments")
    owner = refs[0][0]
    stacks: list[str] = []
    for ref_owner, repo in refs:
        mirror = gitops.ensure_mirror(workdir, ref_owner, repo)
        stacks += [s for s in detect.detect(mirror) if s not in stacks]
    text = initcmd.render_project_toml(args.name or refs[0][1], owner, [r for _, r in refs], stacks)
    if not args.write:
        print(text)
        return 0
    target = Path(args.write)
    if target.exists() and not args.force:
        raise ValueError(f"{target} exists; pass --force to overwrite")
    target.write_text(text)
    print(f"wrote {target}")
    return 0


def cmd_doctor(cfg: Config | None, args: argparse.Namespace, config_error: str = "") -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, cmd: list[str]) -> None:
        try:
            proc = run(cmd, check=False, timeout=30)
            detail = (proc.stdout or proc.stderr).strip().splitlines()
            results.append((name, proc.returncode == 0, detail[0] if detail else ""))
        except Exception as exc:
            results.append((name, False, str(exc)))

    check("gh auth", ["gh", "auth", "status"])
    check("git", ["git", "--version"])
    claude_bin = cfg.agent.claude_bin if cfg else "claude"
    check("claude", [claude_bin, "--version"])
    if cfg:
        results.append(("config", True, str(cfg.source)))
        lim = cfg.limits
        results.append(("limits", True, (
            f"per call ${lim.max_budget_usd:g}, per issue ${lim.max_cost_usd_per_issue:g}, "
            f"per run {lim.max_run_minutes} min, per day ${cfg.max_cost_usd_per_day:g}, "
            f"consecutive failures {cfg.max_consecutive_failures}"
        )))
        try:
            cfg.workdir.mkdir(parents=True, exist_ok=True)
            probe = cfg.workdir / ".bishop-probe"
            probe.write_text("x")
            probe.unlink()
            results.append(("workdir writable", True, str(cfg.workdir)))
        except OSError as exc:
            results.append(("workdir writable", False, str(exc)))
    else:
        results.append(("config", False, config_error))
    for name, ok, detail in results:
        print(f"{'ok' if ok else 'FAIL':4}  {name}: {detail}")
    for name, cmd in _optional_checks(cfg):
        proc = run(cmd, check=False, timeout=30) if shutil.which(cmd[0]) else None
        print(f"{'ok' if proc and proc.returncode == 0 else 'warn':4}  {name}")
    token_ok, token_detail = tokencheck.packages_token_status()
    print(f"{'ok' if token_ok else 'warn':4}  packages token: {token_detail}")
    return 0 if all(ok for _, ok, _ in results) else 1


def _optional_checks(cfg: Config | None) -> list[tuple[str, list[str]]]:
    text = ""
    for project in (cfg.projects if cfg else []):
        text += " ".join(c for g in project.gates for c in g.run)
        e2e = project.e2e
        text += " ".join(e2e.up + e2e.api + e2e.ui)
        for override in e2e.repos.values():
            text += " ".join(override.get("up", []) + override.get("api", []) + override.get("ui", []))
        text += project.gates_mode
    checks = [("docker", ["docker", "--version"])]
    if "dotnet" in text or "auto" in text:
        checks.append(("dotnet", ["dotnet", "--version"]))
    if "npm" in text or "node" in text or "auto" in text:
        checks.append(("node", ["node", "--version"]))
    return checks


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bishop", description="Local software factory for GitHub issues.")
    parser.add_argument("--config", type=Path, default=None, help="path to the bishop TOML config")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="run the pipeline for issues")
    p.add_argument("refs", nargs="+", metavar="REF")
    p.add_argument("--fresh", action="store_true", help="discard earlier run state")
    p.add_argument("--retry", action="store_true", help="continue a failed or stopped run from its last node")
    p.add_argument("--complexity", choices=COMPLEXITIES, help="force the model tier after planning")
    p.add_argument("--until", choices=UNTIL, help="stop after this stage and keep the state")
    p.add_argument("--no-wait", action="store_true", help="do not wait for a usage limit to reset")
    p = sub.add_parser("watch", help="poll for labeled issues and run them")
    p.add_argument("--interval", type=int, default=300)
    p.add_argument("--once", action="store_true")
    p.add_argument(
        "--for", dest="for_minutes", type=int, default=0, metavar="MINUTES",
        help="stop after this many minutes, when the current work is done",
    )
    p.add_argument("--reset-circuit", action="store_true", help="delete the circuit-open file and start")
    p.add_argument("--complexity", choices=COMPLEXITIES, help="force the model tier after planning")
    p = sub.add_parser("queue", help="add the trigger label to issues")
    p.add_argument("refs", nargs="+", metavar="REF")
    p = sub.add_parser("spec", help="run triage and the spec stage only")
    p.add_argument("ref", metavar="REF")
    p = sub.add_parser("graph", help="print the effective stage graph")
    p.add_argument("--project", default="")
    p.add_argument("--format", choices=["mermaid", "text"], default="mermaid")
    p = sub.add_parser("init", help="print a project config for repositories")
    p.add_argument("repos", nargs="+", metavar="OWNER/REPO")
    p.add_argument("--name", default="")
    p.add_argument("--write", default="")
    p.add_argument("--force", action="store_true")
    sub.add_parser("notify-test", help="send one test notification")
    p = sub.add_parser("usage", help="show the Claude usage and the pause gate")
    p.add_argument("--refresh", action="store_true", help="read the usage with a small Claude call first")
    sub.add_parser("pause", help="pause all new agent calls until `bishop approve`")
    sub.add_parser("approve", help="approve work above the usage pause limit until the window resets")
    p = sub.add_parser("stop", help="stop a run now; continue it later with run --retry")
    p.add_argument("ref", metavar="REF")
    p = sub.add_parser("resume", help="queue a stopped or failed run again from its last step")
    p.add_argument("ref", metavar="REF")
    sub.add_parser("failures", help="list repeated failures")
    p = sub.add_parser("improve", help="open a fix PR for a repeated failure now")
    p.add_argument("--dry-run", action="store_true", help="show the groups that are due")
    p.add_argument("--sig", default="", help="select the group with this signature prefix")
    p.add_argument("--force", action="store_true", help="with --sig, also select a group that is not due")
    p = sub.add_parser("cost", help="show the spent budget from the ledger")
    p.add_argument("--by", choices=["role", "model", "ref"], help="show the cost and the tokens for each role, model or ref")
    sub.add_parser("status", help="show all run states")
    sub.add_parser("labels", help="create the bishop labels in every repo")
    p = sub.add_parser("clean", help="remove worktrees and run folder")
    p.add_argument("ref", metavar="REF")
    p.add_argument("--requeue", action="store_true", help="add the queue label again after the cleanup")
    p = sub.add_parser("propose-tests", help="open the issues that the project defines in [[project.proposal]]")
    p.add_argument("--repo", action="append", help="limit to this repo (repeatable)")
    p.add_argument("--apply", action="store_true", help="create the issues (default is a dry run)")
    sub.add_parser("doctor", help="check the local setup")
    return parser


COMMANDS = {
    "run": cmd_run, "watch": cmd_watch, "queue": cmd_queue, "status": cmd_status,
    "labels": cmd_labels, "clean": cmd_clean, "propose-tests": cmd_propose_tests,
    "spec": cmd_spec, "graph": cmd_graph, "cost": cmd_cost, "notify-test": cmd_notify_test,
    "usage": cmd_usage, "pause": cmd_pause, "approve": cmd_approve, "stop": cmd_stop,
    "resume": cmd_resume, "failures": cmd_failures, "improve": cmd_improve,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    envmod.harden_git(os.environ)
    try:
        if args.command == "init":
            return cmd_init(args)
        if args.command == "doctor":
            try:
                cfg = load_config(args.config)
                return cmd_doctor(cfg, args)
            except (ValueError, FileNotFoundError) as exc:
                return cmd_doctor(None, args, str(exc))
        cfg = load_config(args.config)
        return COMMANDS[args.command](cfg, args)
    except (CommandError, ValueError, FileNotFoundError, KeyError) as exc:
        print(f"bishop: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
