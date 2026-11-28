"""Issue-to-PR pipeline: Factory, Ctx and the stage graph."""
from __future__ import annotations

import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bship import agent, gh, gitops, prompts, shell, state, values
from bship.config import Config, Project
from bship.graph import Stop
from bship.state import RunState

LABELS = {
    "bship": ("5319e7", "Queue this issue for the bship factory"),
    "bship:in-progress": ("fbca04", "bship is working on this issue"),
    "bship:ready": ("0e8a16", "bship opened a reviewed PR that waits for a human merge"),
    "bship:needs-human": ("d93f0b", "bship stopped and needs a human decision"),
    "bship:failed": ("b60205", "bship failed; see the run log"),
    "bship:spec-review": ("c5def5", "bship waits for a human to approve the specification"),
    "bship:spec-approved": ("0e8a16", "A human approved the bship specification"),
}

__all__ = ["Stop", "Ctx", "Factory", "LABELS"]


@dataclass
class Ctx:
    st: RunState
    project: Project
    rd: Path
    issue: gh.Issue | None = None
    complexity_override: str | None = None
    spec_only: bool = False
    focus: str = ""

    @property
    def wt(self) -> Path:
        return self.rd / self.st.repo

    @property
    def e2e_repo(self) -> str:
        repo = self.project.e2e.repo
        return repo if repo and repo != self.st.repo else ""

    @property
    def e2e_wt(self) -> Path | None:
        return self.rd / self.e2e_repo if self.e2e_repo else None

    @property
    def e2e_configured(self) -> bool:
        return bool(self.project.e2e.api or self.project.e2e.ui)

    def writable(self) -> dict[str, Path]:
        repos = {self.st.repo: self.wt}
        if self.e2e_repo:
            repos[self.e2e_repo] = self.e2e_wt
        return {k: v for k, v in repos.items() if not self.focus or k == self.focus}

    def spec_dir(self) -> str:
        slug = gitops.slugify(self.issue.title) if self.issue else ""
        return f"{self.project.spec.dir}/{self.st.number}-{slug}"

    def features_root(self) -> Path:
        if self.e2e_configured:
            return (self.e2e_wt or self.wt) / self.project.e2e.features_dir
        if self.project.spec.commit:
            return self.wt / self.spec_dir() / "features"
        return self.rd / "spec" / "features"


class Factory:
    def __init__(self, cfg: Config, log=None):
        self.cfg = cfg
        self._log_fn = log or (lambda msg: print(msg, flush=True))

    def _log(self, st: RunState, msg: str) -> None:
        self._log_fn(f"{datetime.now():%H:%M:%S} [{st.repo}#{st.number}] {msg}")

    def _log_plain(self, msg: str) -> None:
        self._log_fn(f"{datetime.now():%H:%M:%S} {msg}")

    def run_issue(
        self, owner: str, repo: str, number: int, fresh: bool = False,
        complexity: str | None = None, until: str | None = None, spec_only: bool = False,
    ) -> RunState:
        from bship import stages
        cfg = self.cfg
        project = cfg.project_for(owner, repo)
        rd = state.run_dir(cfg.workdir, owner, repo, number)
        if fresh:
            self._remove_run(owner, repo, number, project)
        st = state.load(rd) or RunState(owner, repo, number)
        if st.stage in state.TERMINAL and not fresh:
            self._log(st, f"already {st.stage}; use --fresh to rerun")
            return st
        ctx = Ctx(st, project, rd, complexity_override=complexity, spec_only=spec_only)
        st.visits = {}
        try:
            ctx.issue = gh.get_issue(owner, repo, number)
            if st.stage != "new":
                self.claim(ctx)
            stages.default_graph(project).run(self, ctx, st.node or None, "specified" if spec_only else until)
        except Stop as stop:
            self._handle_stop(ctx, stop)
        except Exception as exc:
            self._handle_failure(ctx, exc)
        return st

    def claim(self, ctx: Ctx) -> None:
        st, board = ctx.st, ctx.project.board
        if st.claimed or ctx.spec_only:
            return
        gh.edit_labels(
            st.owner, st.repo, st.number, ["bship:in-progress"],
            [self.cfg.trigger_label, "bship:failed", "bship:needs-human"],
        )
        if board.number:
            gh.board_set_status(
                board.owner or st.owner, board.number, ctx.issue.url, board.status_field, board.in_progress
            )
        st.claimed = True

    def _handle_stop(self, ctx: Ctx, stop: Stop) -> None:
        st, rd = ctx.st, ctx.rd
        st.advance(stop.stage, stop.reason)
        self._log(st, f"stopped ({stop.stage}): {stop.reason}")
        if not ctx.spec_only:
            try:
                add = ["bship:needs-human"] if stop.stage == "needs_human" else []
                gh.edit_labels(st.owner, st.repo, st.number, add, ["bship:in-progress"])
                if stop.stage == "needs_human":
                    gh.comment(
                        st.owner, st.repo, st.number,
                        f"**bship stopped ({stop.stage}):** {stop.reason}\n\nRun folder: `{rd}`",
                    )
            except Exception as exc:
                self._log(st, f"label or comment failed: {exc}")
        state.save(st, rd)

    def _handle_failure(self, ctx: Ctx, exc: Exception) -> None:
        st, rd = ctx.st, ctx.rd
        where = st.node or "triage"
        st.advance("failed", f"{type(exc).__name__}: {exc}"[:500])
        self._log(st, f"failed at {where}: {type(exc).__name__}")
        try:
            gh.edit_labels(st.owner, st.repo, st.number, ["bship:failed"], ["bship:in-progress"])
            gh.comment(
                st.owner, st.repo, st.number,
                f"**bship failed** at node `{where}`:\n\n```\n{shell.tail(str(exc), 30)}\n```\n"
                f"Run folder: `{rd}`",
            )
        except Exception as inner:
            self._log(st, f"label or comment failed: {inner}")
        state.save(st, rd)

    def _remove_run(self, owner: str, repo: str, number: int, project: Project) -> None:
        rd = state.run_dir(self.cfg.workdir, owner, repo, number)
        names = {repo, project.e2e.repo, *project.context_repos, *project.repos} - {""}
        for name in names:
            mirror = gitops.mirror_path(self.cfg.workdir, owner, name)
            if mirror.exists():
                try:
                    gitops.remove_worktree(mirror, rd / name)
                except Exception:
                    pass
        shutil.rmtree(rd, ignore_errors=True)
        for name in names:
            mirror = gitops.mirror_path(self.cfg.workdir, owner, name)
            if mirror.exists():
                shell.run(["git", "-C", str(mirror), "worktree", "prune"], check=False)

    def values(self, ctx: Ctx, **extra: str) -> dict[str, str]:
        return values.prompt_values(self, ctx, **extra)

    def call(
        self, ctx: Ctx, *, role: str, model: str, prompt: str, schema: dict, log_name: str,
        read_only: bool, extra: dict | None = None, suffix: str = "",
    ) -> agent.AgentResult:
        text = prompts.render(prompt, **self.values(ctx, **(extra or {}))) + suffix
        result = agent.call(
            cfg=self.cfg, role=role, model=model, prompt=text, schema=schema, cwd=ctx.wt,
            add_dirs=[ctx.rd], read_only=read_only, log_path=ctx.rd / "logs" / f"{log_name}.json",
            timeout=self.cfg.limits.stage_timeout_sec,
        )
        ctx.st.cost_usd += result.cost_usd
        limit = self.cfg.limits.max_cost_usd_per_issue
        if limit and ctx.st.cost_usd > limit:
            raise Stop("needs_human", f"cost ${ctx.st.cost_usd:.2f} is above the limit")
        return result

    def fetch_labels(self, ctx: Ctx) -> list[str]:
        st = ctx.st
        return gh.issue_labels(st.owner, st.repo, st.number)

    def fetch_comments(self, ctx: Ctx) -> list[dict]:
        st = ctx.st
        return gh.issue_comments(st.owner, st.repo, st.number)

    def run_many(
        self, refs: list[tuple[str, str, int]], fresh: bool = False,
        complexity: str | None = None, until: str | None = None,
    ) -> list[RunState | None]:
        def one(ref: tuple[str, str, int]) -> RunState | None:
            try:
                return self.run_issue(*ref, fresh=fresh, complexity=complexity, until=until)
            except Exception as exc:
                self._log_plain(f"[{ref[1]}#{ref[2]}] error: {exc}")
                return None

        with ThreadPoolExecutor(max_workers=max(1, self.cfg.max_parallel)) as pool:
            return list(pool.map(one, refs))

    def watch(self, interval: int, once: bool, complexity: str | None = None) -> None:
        try:
            while True:
                refs: list[tuple[str, str, int]] = []
                for project in self.cfg.projects:
                    for repo in project.repos:
                        for label in (self.cfg.trigger_label, "bship:spec-review"):
                            try:
                                for number, _title in gh.list_labeled(project.owner, repo, label):
                                    ref = (project.owner, repo, number)
                                    if ref not in refs:
                                        refs.append(ref)
                            except Exception as exc:
                                self._log_plain(f"[{repo}] list failed: {exc}")
                if refs:
                    for ref, result in zip(refs, self.run_many(refs, complexity=complexity)):
                        self._log_plain(f"[{ref[1]}#{ref[2]}] → {result.stage if result else 'error'}")
                if once:
                    return
                time.sleep(interval)
        except KeyboardInterrupt:
            self._log_plain("stopping")
