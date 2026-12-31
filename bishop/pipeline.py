"""Issue-to-PR pipeline: Factory, Ctx and the stage graph."""
from __future__ import annotations

import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

from bishop import agent, followup, gh, gitops, graph, guards, improve, ledger, mergegate, notify, prompts, publish, shell, state, usage, values
from bishop import env as envmod
from bishop import review as review_rules
from bishop.config import Config, E2ECfg, Project, e2e_for
from bishop.graph import Stop
from bishop.review import FINDINGS_ACCEPTED_LABEL
from bishop.state import PAUSED_PREFIX, STOPPED_BY_USER, RunState

LABELS = gh.BISHOP_LABELS
CLOSED_ON_GITHUB = "the issue was closed on GitHub"
RESUMED_BY_USER = state.RESUMED_BY_USER
APPROVE_LABEL = "bishop:approve"
LOCAL_LABEL = "bishop:local"
RETRY_LABEL = "bishop:retry"
NO_PUSH_AFTER_STOP = "bishop does not push the work after this kind of stop"
NO_PUSH_AFTER_FAILURE = "bishop does not push the work after a failure"
DETAIL_LINES = 200
DETAIL_CHARS = 30000

__all__ = ["Stop", "Ctx", "Factory", "LABELS"]


def _add_notified(data: dict, ref: str) -> None:
    refs = data.setdefault("notified_refs", [])
    if ref not in refs:
        refs.append(ref)


def clip_detail(text: str, max_lines: int = DETAIL_LINES, max_chars: int = DETAIL_CHARS) -> str:
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[: max_lines // 2] + ["[...]"] + lines[-max_lines // 2:]
    out = "\n".join(lines)
    if len(out) > max_chars:
        out = out[: max_chars // 2] + "\n[...]\n" + out[-max_chars // 2:]
    return out


def stopped_comment(st: RunState) -> str:
    return (
        "**bishop stopped:** a person stopped this run.\n\n"
        f"{notify.pr_line(st.owner, st.prs)}\n\n"
        f"To continue from the last step, run `bishop run --retry {st.owner}/{st.repo}#{st.number}`."
    )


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
    prepared: bool = False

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
        return self.spec_features_root()

    def spec_features_root(self) -> Path:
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
        if stage == "needs_human" and result.history and result.history[-1].get("note") == STOPPED_BY_USER:
            return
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

    def gate_base_env(self) -> dict[str, str]:
        return envmod.gate_env(self.cfg.agent.keep_env, self.cfg.workdir)

    def run_issue(
        self, owner: str, repo: str, number: int, fresh: bool = False,
        complexity: str | None = None, until: str | None = None, spec_only: bool = False,
        retry: bool = False,
    ) -> RunState:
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
            st.advance(state.last_checkpoint(st), RESUMED_BY_USER)
            st.gates = []
            state.reset_budgets(st)
            st.claimed = False
            self._log(st, f"retry from node {st.node}")
        if st.stage in state.TERMINAL and not fresh:
            self._log(st, f"already {st.stage}; use --fresh to rerun")
            return st
        if retry:
            (rd / "stop-requested").unlink(missing_ok=True)
            st.active_seconds = 0.0
            st.resume_after = ""
        resume = state.resume_time(st)
        if resume and resume > self.now():
            self._log(st, f"waiting for the usage limit until {resume:%H:%M}")
            return st
        st.resume_after = ""
        st.detail = ""
        if not st.started_at:
            st.started_at = datetime.now().isoformat(timespec="seconds")
        entered = graph.clock()
        ctx = Ctx(st, project, rd, complexity_override=complexity, spec_only=spec_only, entered_at=entered)
        st.visits = {}
        try:
            ctx.issue = gh.get_issue(owner, repo, number)
            self.check_trust(ctx)
            if st.stage not in ("new", "waiting") or st.node not in ("", "triage", None):
                self.claim(ctx)
            if st.node not in ("", "triage", None):
                stages.triage.check_blocked(ctx)
            if st.branch:
                stages.workspace.refresh_context(self, ctx)
                stages.workspace.adopt_remote_commits(self, ctx)
            stages.default_graph(project).run(
                self, ctx, st.node or None, "specified" if spec_only else until,
                on_step=lambda: self.publish_state(st),
            )
        except Stop as stop:
            self._handle_stop(ctx, stop)
        except Exception as exc:
            self._handle_failure(ctx, exc)
        finally:
            st.active_seconds += graph.clock() - entered
            state.save(st, rd)
            self.publish_state(st)
            state.save(st, rd)
        return st

    def publish_state(self, st: RunState) -> None:
        publish.publish(st, self.cfg.publish_state, self.now(), self._log_plain)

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

    def trusted_authors(self, owner: str) -> set[str]:
        return set(self.cfg.trusted_authors or [owner])

    def trusted_labelers(self, owner: str) -> set[str]:
        return set(self.cfg.trusted_labelers or [owner])

    def _label_trusted(self, ref: tuple[str, str, int], label: str) -> bool:
        owner = self.cfg.project_for(ref[0], ref[1]).owner
        try:
            facts = gh.issue_trust_facts(*ref, label)
        except Exception as exc:
            self._log_plain(f"[{ref[1]}#{ref[2]}] trust check for {label} failed: {exc}")
            return False
        if facts.labeler in self.trusted_labelers(owner):
            return True
        try:
            gh.edit_labels(*ref, [], [label])
            gh.comment(
                *ref,
                f"**bishop ignored the label `{label}`:** {facts.labeler or 'nobody'} is not a trusted labeler.",
            )
        except Exception as exc:
            self._log_plain(f"[{ref[1]}#{ref[2]}] label or comment failed: {exc}")
        return False

    def check_trust(self, ctx: Ctx) -> None:
        st = ctx.st
        owner = ctx.project.owner
        authors = self.trusted_authors(owner)
        labelers = self.trusted_labelers(owner)
        trigger = self.cfg.trigger_label
        facts = gh.issue_trust_facts(st.owner, st.repo, st.number, trigger)
        if facts.author not in authors:
            raise Stop("needs_human", f"the issue author {facts.author or 'unknown'} is not a trusted author")
        untrusted = sorted(facts.editors - authors)
        if untrusted:
            raise Stop("needs_human", f"the issue was edited by {', '.join(untrusted)}, who is not a trusted author")
        if facts.labeler not in labelers:
            raise Stop(
                "needs_human",
                f"the label {trigger} was added by {facts.labeler or 'nobody'}, who is not a trusted labeler",
            )

    def notify_run(self, ctx: Ctx, event: str, title_stage: str, reason: str, detail: str = "") -> None:
        st = ctx.st
        ref = f"{st.owner}/{st.repo}#{st.number}"
        body = notify.render_body(
            now=self.now(), ref=ref, issue_url=ctx.issue.url if ctx.issue else "",
            prs=[f"{repo}#{pr}" for repo, pr in st.prs.items()], why=reason,
            detail=detail or st.detail, run_folder=str(ctx.rd), cost=st.cost_usd,
            next=notify.next_step(title_stage, ref, self._cloud()), links=self._links(ctx), text=st.stop_text,
            where=f"node `{st.node}` · stage `{st.stage}`",
        )
        notify.send(self.cfg, event, notify.stop_title(ref, title_stage, reason), body, self._log_plain, self.now(), ref=ref)

    def _links(self, ctx: Ctx) -> list[str]:
        st = ctx.st
        links = notify.pr_links(st.owner, st.prs)
        if st.ci_url:
            links.append(f"[last CI run]({st.ci_url})")
        return links

    def _link_lines(self, ctx: Ctx, why_none: str = "") -> list[str]:
        st = ctx.st
        lines = [notify.pr_line(st.owner, st.prs, why_none), ""]
        if st.ci_url:
            lines += [f"**CI:** [last CI run]({st.ci_url})", ""]
        return lines

    def _push_wip(self, ctx: Ctx) -> str:
        st = ctx.st
        held_back: list[str] = []
        try:
            short = st.history[-1].get("note", "") if st.history else ""
            if st.prs:
                return ""
            for repo, wt in ctx.writable().items():
                if not wt.exists():
                    continue
                base = ctx.base_for(repo)
                if gitops.has_changes(wt):
                    shell.run(["git", "-C", str(wt), "add", "-A"])
                    staged = shell.run(["git", "-C", str(wt), "diff", "--cached"]).stdout
                    hits = guards.secret_hits(staged) + guards.size_hits(staged, ctx.project.max_diff_lines) + guards.gitleaks_hits(wt)
                    if hits:
                        shell.run(["git", "-C", str(wt), "reset", "-q"])
                        held_back.append(f"{repo}: {'; '.join(hits[:3])}")
                        self._log(st, f"WIP push skipped in {held_back[-1]}")
                        continue
                    gitops.commit_all(wt, f"WIP: stopped at {st.node or 'unknown'}", short, self.cfg.commit_trailer)
                ahead = shell.run(["git", "-C", str(wt), "rev-list", "--count", f"origin/{base}..HEAD"]).stdout
                if int(ahead.strip() or 0) == 0:
                    continue
                hits = guards.branch_hits(wt, base, ctx.project)
                if hits:
                    held_back.append(f"{repo}: {'; '.join(hits[:3])}")
                    self._log(st, f"WIP push skipped in {held_back[-1]}")
                    continue
                held = mergegate.push_held(ctx.project, wt, base)
                if held and st.push_approved.get(repo) != mergegate.digest(mergegate.held_diff(wt, base, held)):
                    held_back.append(f"{repo}: files in review_paths: {', '.join(held[:5])}")
                    self._log(st, f"WIP push skipped in {held_back[-1]}")
                    continue
                branch = ctx.branch_for(repo)
                gitops.push(wt, branch)
                title = ctx.issue.title if ctx.issue else f"{st.repo}#{st.number}"
                body = (
                    "bishop stopped this run before the review. The branch holds the work so far.\n\n"
                    f"Related: {st.owner}/{st.repo}#{st.number}\n\n**Reason:** {short}\n\n" + self.cfg.pr_footer
                )
                pr = gh.create_pr(st.owner, repo, branch, base, f"[WIP] {title}", body, draft=True)
                st.prs[repo] = pr
                gh.edit_labels(st.owner, repo, pr, ["bishop:needs-human"], [])
        except Exception as exc:
            self._log(st, f"WIP push failed: {exc}")
            return "" if st.prs else f"the push failed: {notify.short_reason(str(exc))}"
        if st.prs:
            return ""
        if held_back:
            return "a check stopped the push: " + "; ".join(held_back)
        return "the branch has no work to push"

    def notify_factory(self, event: str, title: str, why: str, next_step: str, detail: str = "") -> None:
        body = notify.render_body(
            now=self.now(), ref="factory", issue_url="", prs=[], why=why, detail=detail,
            run_folder=str(self.cfg.workdir), cost=0.0, next=next_step,
        )
        notify.send(self.cfg, event, title, body, self._log_plain, self.now())

    def _record_failure(self, st: RunState, stage: str, reason: str, rd: Path, detail: str = "") -> None:
        try:
            improve.record_stop(self.cfg.workdir, st, stage, reason, rd, self.now(), detail=detail)
        except Exception as exc:
            self._log(st, f"failure record failed: {exc}")

    def _handle_stop(self, ctx: Ctx, stop: Stop) -> None:
        st, rd = ctx.st, ctx.rd
        full = stop.reason
        short = notify.short_reason(full)
        st.stop_text = full if short != full else ""
        st.advance(stop.stage, short)
        self._log(st, f"stopped ({stop.stage}): {short}")
        if not ctx.spec_only:
            self._record_failure(st, stop.stage, short, rd)
        if stop.reason == STOPPED_BY_USER:
            self._finish_user_stop(st, rd, ctx.spec_only)
            return
        if stop.reason.startswith(PAUSED_PREFIX):
            self._finish_pause(ctx, stop.reason[len(PAUSED_PREFIX):])
            return
        wip_note = ""
        if stop.stage == "needs_human" and not ctx.spec_only:
            wip_note = self._push_wip(ctx) if stop.publish_work else NO_PUSH_AFTER_STOP
        if not ctx.spec_only:
            if stop.stage == "waiting" and st.resume_after:
                self.notify_run(ctx, "waiting_limit", "waiting", short)
            elif stop.reason.startswith("the daily budget"):
                self.notify_factory(
                    "daily_budget", "bishop: the daily budget is used", short,
                    "Wait for the next day, or raise max_cost_usd_per_day.",
                )
        if not ctx.spec_only:
            try:
                add = ["bishop:needs-human"] if stop.stage == "needs_human" else []
                if stop.stage == "waiting" and (
                    st.resume_after or stop.reason.startswith(("the daily budget", "blocked by"))
                ):
                    add.append(self.cfg.trigger_label)
                gh.edit_labels(st.owner, st.repo, st.number, add, ["bishop:in-progress"])
                if stop.stage == "needs_human":
                    gh.comment(st.owner, st.repo, st.number, self._stop_comment(ctx, short, wip_note))
            except Exception as exc:
                self._log(st, f"label or comment failed: {exc}")
        state.save(st, rd)

    def _stop_comment(self, ctx: Ctx, short: str, wip_note: str = "") -> str:
        st = ctx.st
        ref = f"{st.owner}/{st.repo}#{st.number}"
        lines = [
            "### bishop stopped: needs a person", "",
            f"**Reason:** {short}", "",
            f"**Where:** node `{st.node or '-'}` · stage `{st.stage}` · cost ${st.cost_usd:.2f}", "",
        ]
        lines += self._link_lines(ctx, wip_note)
        if st.stop_text:
            lines += ["<details><summary>Full text</summary>", "", st.stop_text, "", "</details>", ""]
        if st.node == "review" and st.reviews:
            findings = review_rules.render_fix_list(st.reviews[-1].get("findings", []))
            if findings:
                lines += ["<details><summary>Findings of the last review</summary>", "", findings, "", "</details>", ""]
        if st.detail:
            detail = "\n".join(
                "'''" if ln.strip() == "```" else ln for ln in clip_detail(st.detail).splitlines()
            )
            lines += ["<details><summary>Output of the failed step</summary>", "", "```", detail, "```", "", "</details>", ""]
        lines += [f"**Next step:** {notify.next_step('needs_human', ref, self._cloud())}", "", f"Run folder: `{ctx.rd}`"]
        return "\n".join(lines)

    def _cloud(self) -> bool:
        return getattr(self.cfg, "executor", "any") == "cloud"

    def _finish_user_stop(self, st: RunState, rd: Path, spec_only: bool = False) -> None:
        if not spec_only:
            try:
                gh.edit_labels(
                    st.owner, st.repo, st.number, ["bishop:needs-human"],
                    ["bishop:in-progress", self.cfg.trigger_label, "bishop:paused"],
                )
                gh.comment(st.owner, st.repo, st.number, stopped_comment(st))
            except Exception as exc:
                self._log(st, f"label or comment failed: {exc}")
        (rd / "stop-requested").unlink(missing_ok=True)
        state.save(st, rd)

    def _finish_pause(self, ctx: Ctx, reason: str) -> None:
        st, rd = ctx.st, ctx.rd
        if not ctx.spec_only:
            try:
                gh.edit_labels(
                    st.owner, st.repo, st.number, [self.cfg.trigger_label, "bishop:paused"],
                    ["bishop:in-progress"],
                )
                gh.comment(
                    st.owner, st.repo, st.number,
                    f"**bishop paused:** {reason}.\n\nThe run keeps its progress. It resumes from the "
                    f"`{st.node}` step after an approval or after the usage window resets. To approve, add the label `bishop:approve` to this issue or run `bishop approve`.",
                )
                ref = f"{st.owner}/{st.repo}#{st.number}"
                usage.update_pause(self.cfg.workdir, lambda d: _add_notified(d, ref))
            except Exception as exc:
                self._log(st, f"label or comment failed: {exc}")
        state.save(st, rd)

    def _handle_failure(self, ctx: Ctx, exc: Exception) -> None:
        st, rd = ctx.st, ctx.rd
        where = st.node or "triage"
        st.advance("failed", f"{type(exc).__name__}: {exc}"[:500])
        self._log(st, f"failed at {where}: {type(exc).__name__}")
        if not ctx.spec_only:
            self._record_failure(
                st, "failed", f"{type(exc).__name__} at node {where}: {shell.tail(str(exc), 3)}", rd,
                detail=str(exc),
            )
        if not ctx.spec_only:
            self.notify_run(ctx, "failed", "failed", f"{type(exc).__name__} at node {where}", shell.tail(str(exc), 30))
        try:
            gh.edit_labels(st.owner, st.repo, st.number, ["bishop:failed"], ["bishop:in-progress"])
            ref = f"{st.owner}/{st.repo}#{st.number}"
            lines = [
                "### bishop failed", "",
                f"**Reason:** {type(exc).__name__} at node `{where}`", "",
                f"**Where:** node `{st.node or '-'}` · stage `{st.stage}` · cost ${st.cost_usd:.2f}", "",
            ]
            lines += self._link_lines(ctx, NO_PUSH_AFTER_FAILURE)
            lines += [
                "<details><summary>Error</summary>", "", "```text", shell.tail(str(exc), 30), "```", "", "</details>", "",
                f"**Next step:** {notify.next_step('failed', ref, self._cloud())}", "", f"Run folder: `{rd}`",
            ]
            gh.comment(st.owner, st.repo, st.number, "\n".join(lines))
        except Exception as inner:
            self._log(st, f"label or comment failed: {inner}")
        state.save(st, rd)

    def _remove_run(self, owner: str, repo: str, number: int, project: Project) -> None:
        rd = state.run_dir(self.cfg.workdir, owner, repo, number)
        loaded = state.load(rd)
        branch = loaded.branch if loaded else ""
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
                if branch:
                    shell.run(["git", "-C", str(mirror), "branch", "-D", branch], check=False)

    def values(self, ctx: Ctx, **extra: str) -> dict[str, str]:
        return values.prompt_values(self, ctx, **extra)

    def call(
        self, ctx: Ctx, *, role: str, model: str, prompt: str, schema: dict, log_name: str,
        read_only: bool, extra: dict | None = None, suffix: str = "", session: str = "",
    ) -> agent.AgentResult:
        text = prompts.render(prompt, **self.values(ctx, **(extra or {}))) + suffix
        self._check_stop(ctx)
        gate = self.usage_gate()
        if gate.status == "paused":
            raise Stop("waiting", PAUSED_PREFIX + gate.reason)
        if self.daily_budget_used():
            raise Stop("waiting", f"the daily budget of ${self.cfg.max_cost_usd_per_day:.2f} is used")
        from bishop.stages import workspace

        workspace.prepare(self, ctx)
        keep = bool(session) and self.cfg.agent.reuse_session
        before = {}
        if read_only:
            before = {
                repo: guards.snapshot(wt) for repo, wt in ctx.writable().items() if wt is not None and wt.exists()
            }
        prior = (ctx.st.sessions.get(session) or {}) if keep else {}
        try:
            result = agent.call(
                cfg=self.cfg, role=role, model=model, prompt=text, schema=schema, cwd=ctx.wt,
                add_dirs=[ctx.rd], read_only=read_only, log_path=ctx.rd / "logs" / f"{log_name}.json",
                timeout=self.cfg.limits.stage_timeout_sec,
                persist=keep, resume=prior.get("id", "") if prior.get("model") == model else "",
                stage=session if keep else "",
            )
        except agent.UsageLimit as limit:
            reset = limit.reset_at or self.now() + timedelta(
                minutes=self.cfg.limits.limit_fallback_wait_minutes
            )
            resume = reset + timedelta(minutes=2)
            ctx.st.resume_after = resume.isoformat(timespec="seconds")
            raise Stop("waiting", f"usage limit ({limit.kind}); resumes at {resume:%H:%M}") from limit
        except agent.AgentError:
            self._check_stop(ctx)
            raise
        for repo, tree in before.items():
            guards.restore_snapshot(
                ctx.writable()[repo], tree, lambda m: self._log(ctx.st, m), what=f"change by the read-only {role} agent",
            )
        if result.usage:
            usage.save_snapshot(self.cfg.workdir, result.usage)
        self._check_stop(ctx)
        ctx.st.cost_usd += result.cost_usd
        if keep and result.session_id:
            ctx.st.sessions[session] = {"id": result.session_id, "model": model}
        tokens = result.tokens or {}
        ledger.append(self.cfg.workdir, {
            "at": datetime.now().isoformat(timespec="seconds"),
            "ref": f"{ctx.st.owner}/{ctx.st.repo}#{ctx.st.number}",
            "role": role, "model": model, "cost_usd": result.cost_usd,
            "input_tokens": tokens.get("input", 0), "output_tokens": tokens.get("output", 0),
            "cache_read_tokens": tokens.get("cache_read", 0), "cache_write_tokens": tokens.get("cache_write", 0),
            "turns": result.turns, "seconds": round(result.seconds, 1), "resumed": result.resumed,
        })
        limit = self.cfg.limits.max_cost_usd_per_issue
        if limit and ctx.st.cost_usd > limit:
            raise Stop("needs_human", f"cost ${ctx.st.cost_usd:.2f} is above the limit")
        return result

    def _check_stop(self, ctx: Ctx) -> None:
        if (ctx.rd / "stop-requested").exists():
            raise Stop("needs_human", STOPPED_BY_USER)

    def refresh_usage(self) -> None:
        snap = usage.load_snapshot(self.cfg.workdir)
        if snap is not None and usage.age_minutes(snap, self.now()) < self.cfg.limits.usage_probe_minutes:
            return
        fresh = usage.probe(self.cfg.agent.claude_bin, self.cfg.workdir, log=self._log_plain)
        if fresh:
            usage.save_snapshot(self.cfg.workdir, fresh)

    def usage_gate(self) -> usage.Gate:
        limits = self.cfg.limits
        snap = usage.load_snapshot(self.cfg.workdir)
        gate = usage.evaluate(self.cfg.workdir, snap, limits.usage_pause_at, limits.usage_warn_at, self.now())
        if gate.changed:
            self._on_gate_change(gate)
        return gate

    def _on_gate_change(self, gate: usage.Gate) -> None:
        if gate.status == "warn":
            pause_at = round(self.cfg.limits.usage_pause_at * 100)
            self._log_plain(f"usage warning: {gate.reason}")
            self.notify_factory(
                "usage_warning", "bishop: Claude usage is close to the pause limit", gate.reason,
                f"bishop pauses at {pause_at}%. To pause now, run `bishop pause` or use bishop-monitor.",
            )
        elif gate.status == "paused":
            manual = usage.read_pause(self.cfg.workdir).get("manual")
            title = "bishop: paused by the user" if manual else "bishop: paused at high Claude usage"
            self._log_plain(f"paused: {gate.reason}")
            self.notify_factory(
                "usage_pause", title, gate.reason,
                "To continue, add the label `bishop:approve` to a paused issue, run `bishop approve`, "
                "or use the Approve button in bishop-monitor. "
                f"Otherwise bishop resumes by itself after the usage window resets{self._reset_suffix(gate)}.",
            )

    @staticmethod
    def _reset_suffix(gate: usage.Gate) -> str:
        if not gate.resets_at:
            return ""
        return f" at {datetime.fromtimestamp(gate.resets_at):%H:%M}"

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

        if refs:
            self.refresh_usage()
        groups: dict[tuple[str, str], list[tuple[str, str, int]]] = {}
        for ref in refs:
            groups.setdefault((ref[0], ref[1]), []).append(ref)
        results: dict[tuple[str, str, int], RunState | None] = {}

        def run_group(group: list[tuple[str, str, int]]) -> None:
            for ref in group:
                results[ref] = one(ref)

        with ThreadPoolExecutor(max_workers=max(1, self.cfg.max_parallel)) as pool:
            list(pool.map(run_group, groups.values()))
        return [results[r] for r in refs]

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

    def _local_numbers(self, owner: str, repo: str) -> set[int]:
        if self.cfg.executor == "any":
            return set()
        return {number for number, _title in gh.list_labeled(owner, repo, LOCAL_LABEL)}

    def _runs_here(self, number: int, local: set[int]) -> bool:
        return self.cfg.executor == "any" or (number in local) == (self.cfg.executor == "local")

    def _tagged_refs(self) -> list[tuple[str, str, int]]:
        refs: list[tuple[str, str, int]] = []
        trigger = self.cfg.trigger_label
        labels = (trigger, "bishop:spec-review", "bishop:in-progress", "bishop:paused")
        for project in self.cfg.projects:
            for repo in project.repos:
                try:
                    local = self._local_numbers(project.owner, repo)
                except Exception as exc:
                    self._log_plain(f"[{repo}] list failed: {exc}")
                    continue
                for label in labels:
                    try:
                        for number, _title in gh.list_labeled(project.owner, repo, label):
                            ref = (project.owner, repo, number)
                            if ref in refs or not self._owns(ref, label, local):
                                continue
                            refs.append(ref)
                    except Exception as exc:
                        self._log_plain(f"[{repo}] list failed: {exc}")
        return refs

    def _owns(self, ref: tuple[str, str, int], label: str, local: set[int]) -> bool:
        if self.cfg.executor == "any":
            return True
        if not self._runs_here(ref[2], local):
            return False
        if label != self.cfg.trigger_label and state.load(state.run_dir(self.cfg.workdir, *ref)) is None:
            self._log_plain(f"[{ref[1]}#{ref[2]}] {label} without a run state here; another executor owns it")
            return False
        return True

    def _approve_by_label(self) -> bool:
        found: list[tuple[str, str, int]] = []
        for project in self.cfg.projects:
            for repo in project.repos:
                try:
                    numbers = [number for number, _title in gh.list_labeled(project.owner, repo, APPROVE_LABEL)]
                    local = self._local_numbers(project.owner, repo) if numbers else set()
                except Exception as exc:
                    self._log_plain(f"[{repo}] list failed: {exc}")
                    continue
                for number in numbers:
                    ref = (project.owner, repo, number)
                    if self._runs_here(number, local) and self._label_trusted(ref, APPROVE_LABEL):
                        found.append(ref)
        if not found:
            return False
        until = usage.approve(self.cfg.workdir, self.now())
        text = f"bishop continues until {until:%H:%M}, when the usage window resets" if until else (
            "the manual pause is removed; the usage pause stays active"
        )
        self._log_plain(f"approved by the label {APPROVE_LABEL}: {text}")
        for ref in found:
            try:
                gh.edit_labels(*ref, [], [APPROVE_LABEL])
                gh.comment(
                    *ref, f"**bishop approved:** {text}.",
                )
            except Exception as exc:
                self._log_plain(f"[{ref[1]}#{ref[2]}] approve label or comment failed: {exc}")
        return True

    def resume(
        self, owner: str, repo: str, number: int, approve_push: bool = False, accept_findings: bool = False,
    ) -> tuple[bool, str]:
        ref = f"{owner}/{repo}#{number}"
        rd = state.run_dir(self.cfg.workdir, owner, repo, number)
        st = state.load(rd)
        if st is None:
            return False, f"{ref}: no run found"
        if st.stage not in ("needs_human", "failed"):
            return False, f"{ref} is {st.stage}; only needs_human or failed runs can be resumed"
        if not state.acquire_lock(rd):
            return False, f"{ref} is running"
        try:
            checkpoint = state.last_checkpoint(st)
            release_only = checkpoint == "done"
            st.advance(checkpoint, RESUMED_BY_USER)
            st.awaiting_merge = release_only
            st.claimed = False
            st.resume_after = ""
            st.gates = []
            state.reset_budgets(st)
            if approve_push:
                st.push_approved = {**st.push_approved, **st.push_pending}
                st.push_pending = {}
            if accept_findings:
                st.findings_accepted = {**st.findings_accepted, **st.findings_pending}
                st.findings_pending = {}
            (rd / "stop-requested").unlink(missing_ok=True)
            state.save(st, rd)
            reasons = [text for text, given in (
                ("a person approved the push of the held files", approve_push),
                ("a person accepted the open review findings", accept_findings),
            ) if given]
            who = " and ".join(reasons) or "a person resumed this run"
            try:
                gh.edit_labels(owner, repo, number, ["bishop:ready" if release_only else self.cfg.trigger_label],
                               ["bishop:needs-human", "bishop:failed", "bishop:paused"])
                gh.comment(owner, repo, number,
                           f"**bishop resumed:** {who}. "
                           f"The watcher continues it from the `{st.node or checkpoint}` step.")
            except Exception as exc:
                self._log_plain(f"label or comment failed: {exc}")
        finally:
            state.release_lock(rd)
        return True, f"{ref} is queued again from the {checkpoint} stage ({st.node or 'start'} step)"

    def _retry_by_label(self) -> None:
        for project in self.cfg.projects:
            for repo in project.repos:
                try:
                    retries, approvals, accepts = (
                        {number for number, _title in gh.list_labeled(project.owner, repo, label)}
                        for label in (RETRY_LABEL, mergegate.PUSH_APPROVED_LABEL, FINDINGS_ACCEPTED_LABEL)
                    )
                    local = self._local_numbers(project.owner, repo) if retries | approvals | accepts else set()
                except Exception as exc:
                    self._log_plain(f"[{repo}] list failed: {exc}")
                    continue
                for number in sorted(retries | approvals | accepts):
                    if not self._runs_here(number, local):
                        continue
                    ref = (project.owner, repo, number)
                    approve = number in approvals and self._label_trusted(ref, mergegate.PUSH_APPROVED_LABEL)
                    accept = number in accepts and self._label_trusted(ref, FINDINGS_ACCEPTED_LABEL)
                    retry = number in retries and self._label_trusted(ref, RETRY_LABEL)
                    labels = [label for label, trusted in (
                        (mergegate.PUSH_APPROVED_LABEL, approve), (FINDINGS_ACCEPTED_LABEL, accept),
                        (RETRY_LABEL, retry),
                    ) if trusted]
                    if not labels:
                        continue
                    ok, text = self.resume(*ref, approve_push=approve, accept_findings=accept)
                    self._log_plain(f"retry by the label {' and '.join(labels)}: {text}")
                    try:
                        gh.edit_labels(*ref, [], labels)
                        if not ok:
                            gh.comment(
                                *ref,
                                f"**bishop did not retry:** {text}. To start a new run, add the label "
                                f"`{self.cfg.trigger_label}`.",
                            )
                    except Exception as exc:
                        self._log_plain(f"[{repo}#{number}] retry label or comment failed: {exc}")

    def _mark_paused_items(self, gate: usage.Gate) -> None:
        notified = set(usage.read_pause(self.cfg.workdir).get("notified_refs", []))
        for ref in self._tagged_refs():
            name = f"{ref[0]}/{ref[1]}#{ref[2]}"
            if name in notified:
                continue
            try:
                gh.edit_labels(*ref, ["bishop:paused"], [])
                gh.comment(
                    *ref,
                    f"**bishop paused:** {gate.reason}.\n\nbishop does not start or continue work on this "
                    "issue until somebody approves (add the label `bishop:approve` to this issue, run "
                    "`bishop approve`, or use bishop-monitor) or the usage "
                    f"window resets{self._reset_suffix(gate)}. Work that started keeps its progress and "
                    "resumes from where it stopped.",
                )
                usage.update_pause(self.cfg.workdir, lambda d, n=name: _add_notified(d, n))
            except Exception as exc:
                self._log_plain(f"[{ref[1]}#{ref[2]}] pause label or comment failed: {exc}")

    def _mark_resumed_items(self, gate: usage.Gate) -> None:
        for name in list(usage.read_pause(self.cfg.workdir).get("notified_refs", [])):
            try:
                owner_repo, number = name.rsplit("#", 1)
                owner, repo = owner_repo.split("/", 1)
                gh.edit_labels(owner, repo, int(number), [], ["bishop:paused"])
                gh.comment(owner, repo, int(number), f"**bishop resumed:** {gate.reason}.")
            except Exception as exc:
                self._log_plain(f"[{name}] resume label or comment failed: {exc}")
        usage.update_pause(self.cfg.workdir, lambda d: d.__setitem__("notified_refs", []))

    def _close_finished_runs(self) -> None:
        for st in state.list_all(self.cfg.workdir):
            if st.stage not in ("needs_human", "failed"):
                continue
            ref = f"{st.owner}/{st.repo}#{st.number}"
            try:
                if gh.issue_state(st.owner, st.repo, st.number) != "CLOSED":
                    continue
                rd = state.run_dir(self.cfg.workdir, st.owner, st.repo, st.number)
                if not state.acquire_lock(rd):
                    continue
                try:
                    st.advance("closed", CLOSED_ON_GITHUB)
                    state.save(st, rd)
                finally:
                    state.release_lock(rd)
                gh.edit_labels(st.owner, st.repo, st.number, [], ["bishop:needs-human", "bishop:failed"])
                self._log_plain(f"[{st.repo}#{st.number}] closed: {CLOSED_ON_GITHUB}")
            except Exception as exc:
                self._log_plain(f"[{ref}] close check failed: {exc}")

    def _follow_up(self) -> None:
        try:
            followup.check_awaiting(self)
        except Exception as exc:
            self._log_plain(f"follow-up failed: {exc}")
        try:
            self._close_finished_runs()
        except Exception as exc:
            self._log_plain(f"close check failed: {exc}")

    def watch(
        self, interval: int, once: bool, complexity: str | None = None, reset_circuit: bool = False,
        for_minutes: int = 0,
    ) -> bool:
        flag = self.cfg.workdir / "circuit-open"
        if flag.exists():
            if not reset_circuit:
                self._log_plain(flag.read_text().strip())
                return False
            flag.unlink()
        circuit = Circuit(self.cfg.max_consecutive_failures)
        deadline = self.now() + timedelta(minutes=for_minutes) if for_minutes > 0 else None

        def pause(seconds: float) -> bool:
            if once:
                return False
            if deadline is not None and (deadline - self.now()).total_seconds() <= seconds:
                return False
            time.sleep(seconds)
            return True

        try:
            while True:
                self._retry_by_label()
                refs = self._tagged_refs()
                limits = self.cfg.limits
                snap = usage.load_snapshot(self.cfg.workdir)
                now = self.now()
                if refs or usage.has_expired_window(snap, now) or usage.is_old(snap, now, limits.usage_idle_probe_minutes):
                    self.refresh_usage()
                gate = self.usage_gate()
                if gate.status == "paused" and self._approve_by_label():
                    gate = self.usage_gate()
                if gate.status == "paused":
                    self._log_plain(f"paused: {gate.reason}")
                    self._mark_paused_items(gate)
                    if not pause(interval):
                        return True
                    continue
                if usage.read_pause(self.cfg.workdir).get("notified_refs"):
                    self._mark_resumed_items(gate)
                if self.daily_budget_used():
                    self._log_plain("daily budget used; no new runs until tomorrow")
                    self.notify_factory(
                        "daily_budget", "bishop: the daily budget is used",
                        f"the daily budget of ${self.cfg.max_cost_usd_per_day:.2f} is used",
                        "Wait for the next day, or raise max_cost_usd_per_day.",
                    )
                    if not pause(interval):
                        return True
                    continue
                if refs:
                    refs, wake = self._split_limit_waits(refs)
                    if not refs and wake:
                        self._log_plain(f"usage limit: sleeping until {wake:%H:%M}")
                        if not pause(max(1.0, (wake - self.now()).total_seconds())):
                            return True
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
                        self._follow_up()
                        improve.tick(self)
                        self._open_circuit(circuit)
                        return False
                self._follow_up()
                improve.tick(self)
                if not pause(interval):
                    return True
        except KeyboardInterrupt:
            self._log_plain("stopping")
        return True
