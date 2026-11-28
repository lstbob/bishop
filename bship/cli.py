"""Command line interface."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from bship import gh, gitops, pipeline, proposals, state
from bship.config import Config, load_config
from bship.shell import CommandError, run


COMPLEXITIES = ["simple", "medium", "complex"]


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
    refs = _parse_refs(cfg, args.refs)
    factory = pipeline.Factory(cfg)
    if len(refs) == 1:
        results = [factory.run_issue(*refs[0], fresh=args.fresh, complexity=args.complexity)]
    else:
        results = factory.run_many(refs, fresh=args.fresh, complexity=args.complexity)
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


def cmd_watch(cfg: Config, args: argparse.Namespace) -> int:
    pipeline.Factory(cfg).watch(args.interval, args.once, args.complexity)
    return 0


def cmd_queue(cfg: Config, args: argparse.Namespace) -> int:
    for owner, repo, number in _parse_refs(cfg, args.refs):
        gh.edit_labels(owner, repo, number, [cfg.trigger_label], [])
        print(f"queued {owner}/{repo}#{number}")
    return 0


def cmd_status(cfg: Config, args: argparse.Namespace) -> int:
    states = state.list_all(cfg.workdir)
    if not states:
        print("no runs")
        return 0
    rows = [["issue", "stage", "pr", "rounds(review/ci)", "cost", "last note"]]
    for st in states:
        note = st.history[-1]["note"] if st.history else ""
        rows.append([
            f"{st.owner}/{st.repo}#{st.number}", st.stage,
            f"#{st.pr}" if st.pr else "-", f"{st.review_round}/{st.ci_round}",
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
        rd = state.run_dir(cfg.workdir, owner, repo, number)
        for name in [repo, *[c for c in project.context_repos if c != repo]]:
            mirror = gitops.mirror_path(cfg.workdir, owner, name)
            if mirror.exists():
                gitops.remove_worktree(mirror, rd / name)
        shutil.rmtree(rd, ignore_errors=True)
        print(f"cleaned {owner}/{repo}#{number}")
    return 0


def cmd_propose_tests(cfg: Config, args: argparse.Namespace) -> int:
    wanted = set(args.repo or [])
    for project in cfg.projects:
        for repo in project.repos:
            if wanted and repo not in wanted:
                continue
            if not any(g.name == "unit" for g in cfg.gates_for(project, repo)):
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
    if proposals.has_integration_project(files):
        print(f"{owner}/{repo}: has an integration test project; skipped")
        return
    existing = gh.search_open_issue(owner, repo, proposals.SEARCH_PHRASE)
    if existing:
        print(f"{owner}/{repo}: issue #{existing} already open; skipped")
        return
    name = proposals.solution_name([f for f in files if "/" not in f], repo)
    body = proposals.render_body(repo, name)
    if not apply:
        print(f"{owner}/{repo}: would create '{proposals.TITLE}' (TSQR.{name}.IntegrationTests)")
        return
    print(gh.create_issue(owner, repo, proposals.TITLE, body, [cfg.trigger_label]))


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
        try:
            cfg.workdir.mkdir(parents=True, exist_ok=True)
            probe = cfg.workdir / ".bship-probe"
            probe.write_text("x")
            probe.unlink()
            results.append(("workdir writable", True, str(cfg.workdir)))
        except OSError as exc:
            results.append(("workdir writable", False, str(exc)))
    else:
        results.append(("config", False, config_error))
    for name, ok, detail in results:
        print(f"{'ok' if ok else 'FAIL':4}  {name}: {detail}")
    return 0 if all(ok for _, ok, _ in results) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bship", description="Local software factory for GitHub issues.")
    parser.add_argument("--config", type=Path, default=None, help="path to the bship TOML config")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="run the pipeline for issues")
    p.add_argument("refs", nargs="+", metavar="REF")
    p.add_argument("--fresh", action="store_true", help="discard earlier run state")
    p.add_argument("--complexity", choices=COMPLEXITIES, help="force the model tier after planning")
    p = sub.add_parser("watch", help="poll for labeled issues and run them")
    p.add_argument("--interval", type=int, default=300)
    p.add_argument("--once", action="store_true")
    p.add_argument("--complexity", choices=COMPLEXITIES, help="force the model tier after planning")
    p = sub.add_parser("queue", help="add the trigger label to issues")
    p.add_argument("refs", nargs="+", metavar="REF")
    sub.add_parser("status", help="show all run states")
    sub.add_parser("labels", help="create the bship labels in every repo")
    p = sub.add_parser("clean", help="remove worktrees and run folder")
    p.add_argument("ref", metavar="REF")
    p = sub.add_parser("propose-tests", help="propose integration test issues for .NET repos")
    p.add_argument("--repo", action="append", help="limit to this repo (repeatable)")
    p.add_argument("--apply", action="store_true", help="create the issues (default is a dry run)")
    sub.add_parser("doctor", help="check the local setup")
    return parser


COMMANDS = {
    "run": cmd_run, "watch": cmd_watch, "queue": cmd_queue, "status": cmd_status,
    "labels": cmd_labels, "clean": cmd_clean, "propose-tests": cmd_propose_tests,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "doctor":
            try:
                cfg = load_config(args.config)
                return cmd_doctor(cfg, args)
            except (ValueError, FileNotFoundError) as exc:
                return cmd_doctor(None, args, str(exc))
        cfg = load_config(args.config)
        return COMMANDS[args.command](cfg, args)
    except (CommandError, ValueError, FileNotFoundError, KeyError) as exc:
        print(f"bship: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
