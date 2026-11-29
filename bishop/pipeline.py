"""Issue-to-PR pipeline: Factory, Ctx and the stage graph."""
from __future__ import annotations

import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from bishop import agent, gh, gitops, graph, ledger, notify, prompts, shell, state, values
from bishop.config import Config, E2ECfg, Project, e2e_for
from bishop.graph import Stop
from bishop.state import RunState

LABELS = gh.BISHOP_LABELS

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
    entered_at: float = 0.0

    @property
    def wt(self) -> Path:
        return self.rd / self.st.repo

    @property
    def e2e(self) -> E2ECfg:
        return e2e_for(self.project, self.st.repo, self.wt if self.wt.exists() else None)

    @property
    def base(self) -> str:
        return self.st.base or self.project.default_branch

    def base_for(self, repo: str) -> str:
        if repo == self.e2e_repo and self.st.e2e_base:
            return self.st.e2e_base
        return self.base

    def branch_for(self, repo: str) -> str:
        if repo == self.e2e_repo and self.st.e2e_branch:
            return self.st.e2e_branch
        return self.st.branch

    @property
    def e2e_repo(self) -> str:
        repo = self.e2e.repo
        return repo if repo and repo != self.st.repo else ""

    @property
    def e2e_wt(self) -> Path | None:
        return self.rd / self.e2e_repo if self.e2e_repo else None

    @property
    def e2e_configured(self) -> bool:
        e2e = self.e2e
        return e2e.enabled and bool(e2e.api or e2e.ui)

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
            return (self.e2e_wt or self.wt) / self.e2e.features_dir
        if self.project.spec.commit:
            return self.wt / self.spec_dir() / "features"
        return self.rd / "spec" / "features"


@dataclass
class Circuit:
    limit: int
    streak: int = 0
    refs: list[str] = field(default_factory=list)

    @property
    def tripped(self) -> bool:
        return bool(self.limit) and self.streak >= self.limit

    def record(self, ref: str, result: RunState | None) -> None:
        stage = result.stage if result else None
        if stage is None or stage in ("failed", "needs_human"):
            self.streak += 1
            self.refs.append(ref)
        elif stage == "done":
            self.streak = 0
            self.refs = []


class Factory:
    def __init__(self, cfg: Config, log=None):
        self.cfg = cfg
        self._log_fn = log or (lambda msg: print(msg, flush=True))
        self.now: Callable[[], datetime] = lambda: datetime.now().astimezone()

    def _log(self, st: RunState, msg: str) -> None:
        self._log_fn(f"{datetime.now():%H:%M:%S} [{st.repo}#{st.number}] {msg}")

    def _log_plain(self, msg: str) -> None:
        self._log_fn(f"{datetime.now():%H:%M:%S} {msg}")

    def run_issue(
        self, owner: str, repo: str, number: int, fresh: bool = False,
        complexity: str | None = None, until: str | None = None, spec_only: bool = False,
        retry: bool = False,
    ) -> RunState:
        from bishop import stages
        cfg = self.cfg
        project = cfg.project_for(owner, repo)
        rd = state.run_dir(cfg.workdir, owner, repo, number)
        if fresh:
            self._remove_run(owner, repo, number, project)
        if not state.acquire_lock(rd):
            st = state.load(rd) or RunState(owner, repo, number)
            self._log(st, "another process runs this issue; skipped")
            return st
        try:
            return self._run_locked(owner, repo, number, project, rd, complexity, until, spec_only, retry, fresh)
        finally:
            state.release_lock(rd)

    def _run_locked(self, owner, repo, number, project, rd, complexity, until, spec_only, retry, fresh=False) -> RunState:
        from bishop import stages
        cfg = self.cfg
        st = state.load(rd) or RunState(owner, repo, number)
        if retry and st.stage in ("failed", "needs_human") and st.node:
            st.stage = state.last_checkpoint(st)
            st.claimed = False
            self._log(st, f"retry from node {st.node}")
        if st.stage in state.TERMINAL and not fresh:
            self._log(st, f"already {st.stage}; use --fresh to rerun")
            return st
        if retry:
            st.active_seconds = 0.0
            st.resume_after = ""
        resume = state.resume_time(st)
        if resume and resume > self.now():
            self._log(st, f"waiting for the usage limit until {resume:%H:%M}")
            return st
        st.resume_after = ""
        if not st.started_at:
            st.started_at = datetime.now().isoformat(timespec="seconds")
        entered = graph.clock()
        ctx = Ctx(st, project, rd, complexity_override=complexity, spec_only=spec_only, entered_at=entered)
        st.visits = {}
        try:
            ctx.issue = gh.get_issue(owner, repo, number)
            if st.stage not in ("new", "waiting") or st.node not in ("", "triage", None):
                self.claim(ctx)
            stages.default_graph(project).run(self, ctx, st.node or None, "specified" if spec_only else until)
        except Stop as stop:
            self._handle_stop(ctx, stop)
        except Exception as exc:
            self._handle_failure(ctx, exc)
        finally:
            st.active_seconds += graph.clock() - entered
            state.save(st, rd)
        return st

    def claim(self, ctx: Ctx) -> None:
        st, board = ctx.st, ctx.project.board
        if st.claimed or ctx.spec_only:
            return
        gh.edit_labels(
            st.owner, st.repo, st.number, ["bishop:in-progress"],
            [self.cfg.trigger_label, "bishop:failed", "bishop:needs-human"],
        )
        if board.number:
            gh.board_set_status(
                board.owner or st.owner, board.number, ctx.issue.url, board.status_field, board.in_progress
            )
        st.claimed = True

    def notify_run(self, ctx: Ctx, event: str, title_stage: str, reason: str, detail: str = "") -> None:
        st = ctx.st
        ref = f"{st.owner}/{st.repo}#{st.number}"
        body = notify.render_body(
            now=self.now(), ref=ref, issue_url=ctx.issue.url if ctx.issue else "",
            prs=[f"{repo}#{pr}" for repo, pr in st.prs.items()], why=reason,
            detail=detail or st.detail, run_folder=str(ctx.rd), cost=st.cost_usd,
            next=notify.next_step(title_stage, ref),
        )
        notify.send(self.cfg, event, notify.stop_title(ref, title_stage, reason), body, self._log_plain, self.now())

    def notify_factory(self, event: str, title: str, why: str, next_step: str, detail: str = "") -> None:
        body = notify.render_body(
            now=self.now(), ref="factory", issue_url="", prs=[], why=why, detail=detail,
            run_folder=str(self.cfg.workdir), cost=0.0, next=next_step,
        )
        notify.send(self.cfg, event, title, body, self._log_plain, self.now())

    def _handle_stop(self, ctx: Ctx, stop: Stop) -> None:
        st, rd = ctx.st, ctx.rd
        st.advance(stop.stage, stop.reason)
        self._log(st, f"stopped ({stop.stage}): {stop.reason}")
        if not ctx.spec_only:
            if stop.stage == "needs_human":
                self.notify_run(ctx, "needs_human", "needs_human", stop.reason)
            elif stop.stage == "waiting" and st.resume_after:
                self.notify_run(ctx, "waiting_limit", "waiting", stop.reason)
            elif stop.reason.startswith("the daily budget"):
                self.notify_factory(
                    "daily_budget", "bishop: the daily budget is used", stop.reason,
                    "Wait for the next day, or raise max_cost_usd_per_day.",
                )
        if not ctx.spec_only:
            try:
                add = ["bishop:needs-human"] if stop.stage == "needs_human" else []
                if stop.stage == "waiting" and (st.resume_after or stop.reason.startswith("the daily budget")):
                    add.append(self.cfg.trigger_label)
                gh.edit_labels(st.owner, st.repo, st.number, add, ["bishop:in-progress"])
                if stop.stage == "needs_human":
                    gh.comment(
                        st.owner, st.repo, st.number,
                        f"**bishop stopped ({stop.stage}):** {stop.reason}\n\nRun folder: `{rd}`",
                    )
            except Exception as exc:
                self._log(st, f"label or comment failed: {exc}")
        state.save(st, rd)

    def _handle_failure(self, ctx: Ctx, exc: Exception) -> None:
        st, rd = ctx.st, ctx.rd
        where = st.node or "triage"
        st.advance("failed", f"{type(exc).__name__}: {exc}"[:500])
        self._log(st, f"failed at {where}: {type(exc).__name__}")
        if not ctx.spec_only:
            self.notify_run(ctx, "failed", "failed", f"{type(exc).__name__} at node {where}", shell.tail(str(exc), 30))
        try:
            gh.edit_labels(st.owner, st.repo, st.number, ["bishop:failed"], ["bishop:in-progress"])
            gh.comment(
                st.owner, st.repo, st.number,
                f"**bishop failed** at node `{where}`:\n\n```\n{shell.tail(str(exc), 30)}\n```\n"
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
        if self.daily_budget_used():
            raise Stop("waiting", f"the daily budget of ${self.cfg.max_cost_usd_per_day:.2f} is used")
        try:
            result = agent.call(
                cfg=self.cfg, role=role, model=model, prompt=text, schema=schema, cwd=ctx.wt,
                add_dirs=[ctx.rd], read_only=read_only, log_path=ctx.rd / "logs" / f"{log_name}.json",
                timeout=self.cfg.limits.stage_timeout_sec,
            )
        except agent.UsageLimit as limit:
            reset = limit.reset_at or self.now() + timedelta(
                minutes=self.cfg.limits.limit_fallback_wait_minutes
            )
            resume = reset + timedelta(minutes=2)
            ctx.st.resume_after = resume.isoformat(timespec="seconds")
            raise Stop("waiting", f"usage limit ({limit.kind}); resumes at {resume:%H:%M}") from limit
        ctx.st.cost_usd += result.cost_usd
        ledger.append(self.cfg.workdir, {
            "at": datetime.now().isoformat(timespec="seconds"),
            "ref": f"{ctx.st.owner}/{ctx.st.repo}#{ctx.st.number}",
            "role": role, "model": model, "cost_usd": result.cost_usd,
        })
        limit = self.cfg.limits.max_cost_usd_per_issue
        if limit and ctx.st.cost_usd > limit:
            raise Stop("needs_human", f"cost ${ctx.st.cost_usd:.2f} is above the limit")
        return result

    def daily_budget_used(self) -> bool:
        limit = self.cfg.max_cost_usd_per_day
        return bool(limit) and ledger.spent(self.cfg.workdir, date.today()) >= limit

    def fetch_labels(self, ctx: Ctx) -> list[str]:
        st = ctx.st
        return gh.issue_labels(st.owner, st.repo, st.number)

    def fetch_comments(self, ctx: Ctx) -> list[dict]:
        st = ctx.st
        return gh.issue_comments(st.owner, st.repo, st.number)

    def run_many(
        self, refs: list[tuple[str, str, int]], fresh: bool = False,
        complexity: str | None = None, until: str | None = None, retry: bool = False,
        should_start: Callable[[], bool] | None = None,
        on_result: Callable[[tuple[str, str, int], RunState | None], None] | None = None,
    ) -> list[RunState | None]:
        def one(ref: tuple[str, str, int]) -> RunState | None:
            result = None
            if should_start is not None and not should_start():
                self._log_plain(f"[{ref[1]}#{ref[2]}] skipped: circuit open")
                result = RunState(*ref)
                result.stage = "not_started"
            else:
                try:
                    result = self.run_issue(*ref, fresh=fresh, complexity=complexity, until=until, retry=retry)
                except Exception as exc:
                    self._log_plain(f"[{ref[1]}#{ref[2]}] error: {exc}")
            if on_result is not None:
                on_result(ref, result)
            return result

        with ThreadPoolExecutor(max_workers=max(1, self.cfg.max_parallel)) as pool:
            return list(pool.map(one, refs))

    def _split_limit_waits(
        self, refs: list[tuple[str, str, int]]
    ) -> tuple[list[tuple[str, str, int]], datetime | None]:
        ready: list[tuple[str, str, int]] = []
        waits: list[datetime] = []
        now = self.now()
        for ref in refs:
            loaded = state.load(state.run_dir(self.cfg.workdir, *ref))
            resume = state.resume_time(loaded) if loaded else None
            if resume and resume > now:
                waits.append(resume)
            else:
                ready.append(ref)
        return ready, min(waits) if waits else None

    def _drop_trigger(self, ref: tuple[str, str, int]) -> None:
        trigger = self.cfg.trigger_label
        try:
            if trigger in gh.issue_labels(*ref):
                gh.edit_labels(*ref, [], [trigger])
        except Exception as exc:
            self._log_plain(f"[{ref[1]}#{ref[2]}] label removal failed: {exc}")

    def _open_circuit(self, circuit: Circuit) -> None:
        text = (
            f"circuit open: {circuit.streak} runs in a row failed or stopped; the watcher stops. "
            "Fix the cause, then start it again."
        )
        self._log_plain(text)
        (self.cfg.workdir / "circuit-open").write_text(text + "\nRuns: " + ", ".join(circuit.refs) + "\n")
        self.notify_factory(
            "circuit_open", "bishop: the watcher stopped (circuit open)",
            f"{circuit.streak} runs in a row failed or stopped", "bishop watch --reset-circuit",
            "\n".join(f"- {ref}" for ref in circuit.refs),
        )

    def watch(
        self, interval: int, once: bool, complexity: str | None = None, reset_circuit: bool = False,
    ) -> bool:
        flag = self.cfg.workdir / "circuit-open"
        if flag.exists():
            if not reset_circuit:
                self._log_plain(flag.read_text().strip())
                return False
            flag.unlink()
        circuit = Circuit(self.cfg.max_consecutive_failures)
        try:
            while True:
                if self.daily_budget_used():
                    self._log_plain("daily budget used; no new runs until tomorrow")
                    self.notify_factory(
                        "daily_budget", "bishop: the daily budget is used",
                        f"the daily budget of ${self.cfg.max_cost_usd_per_day:.2f} is used",
                        "Wait for the next day, or raise max_cost_usd_per_day.",
                    )
                    if once:
                        return True
                    time.sleep(interval)
                    continue
                refs: list[tuple[str, str, int]] = []
                for project in self.cfg.projects:
                    for repo in project.repos:
                        for label in (self.cfg.trigger_label, "bishop:spec-review", "bishop:in-progress"):
                            try:
                                for number, _title in gh.list_labeled(project.owner, repo, label):
                                    ref = (project.owner, repo, number)
                                    if ref not in refs:
                                        refs.append(ref)
                            except Exception as exc:
                                self._log_plain(f"[{repo}] list failed: {exc}")
                if refs:
                    refs, wake = self._split_limit_waits(refs)
                    if not refs and wake:
                        self._log_plain(f"usage limit: sleeping until {wake:%H:%M}")
                        if once:
                            return True
                        time.sleep(max(1.0, (wake - self.now()).total_seconds()))
                        continue
                if refs:
                    live = Circuit(circuit.limit, circuit.streak)
                    results = self.run_many(
                        refs, complexity=complexity, should_start=lambda: not live.tripped,
                        on_result=lambda ref, result: live.record(f"{ref[0]}/{ref[1]}#{ref[2]}", result),
                    )
                    for ref, result in zip(refs, results):
                        self._log_plain(f"[{ref[1]}#{ref[2]}] → {result.stage if result else 'error'}")
                        circuit.record(f"{ref[0]}/{ref[1]}#{ref[2]}", result)
                        if result and result.stage in state.TERMINAL:
                            self._drop_trigger(ref)
                    if circuit.tripped or live.tripped:
                        if not circuit.tripped:
                            circuit = live
                        self._open_circuit(circuit)
                        return False
                if once:
                    return True
                time.sleep(interval)
        except KeyboardInterrupt:
            self._log_plain("stopping")
        return True
