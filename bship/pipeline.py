"""Issue-to-PR pipeline."""
from __future__ import annotations

import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bship import agent, gh, gitops, prompts, review, shell, state
from bship.config import Config, Project
from bship.state import RunState

LABELS = {
    "bship": ("5319e7", "Queue this issue for the bship factory"),
    "bship:in-progress": ("fbca04", "bship is working on this issue"),
    "bship:ready": ("0e8a16", "bship opened a reviewed PR that waits for a human merge"),
    "bship:needs-human": ("d93f0b", "bship stopped and needs a human decision"),
    "bship:failed": ("b60205", "bship failed; see the run log"),
}


class Stop(Exception):
    def __init__(self, stage: str, reason: str):
        super().__init__(reason)
        self.stage = stage
        self.reason = reason


@dataclass
class Ctx:
    st: RunState
    issue: gh.Issue
    project: Project
    wt: Path
    rd: Path
    complexity_override: str | None = None


def _bullets(items: list[str], empty: str = "- none") -> str:
    return "\n".join(f"- {i}" for i in items) if items else empty


class Factory:
    def __init__(self, cfg: Config, log=None):
        self.cfg = cfg
        self._log_fn = log or (lambda msg: print(msg, flush=True))

    def _log(self, st: RunState, msg: str) -> None:
        self._log_fn(f"{datetime.now():%H:%M:%S} [{st.repo}#{st.number}] {msg}")

    def _log_plain(self, msg: str) -> None:
        self._log_fn(f"{datetime.now():%H:%M:%S} {msg}")

    def run_issue(
        self, owner: str, repo: str, number: int, fresh: bool = False, complexity: str | None = None
    ) -> RunState:
        cfg = self.cfg
        project = cfg.project_for(owner, repo)
        rd = state.run_dir(cfg.workdir, owner, repo, number)
        if fresh:
            self._remove_run(owner, repo, number, project)
        st = state.load(rd) or RunState(owner, repo, number)
        if st.stage in state.TERMINAL and not fresh:
            self._log(st, f"already {st.stage}; use --fresh to rerun")
            return st
        try:
            issue = gh.get_issue(owner, repo, number)
            if issue.state != "OPEN":
                raise Stop("skipped", "issue is closed")
            if any(issue.title.startswith(p) for p in project.skip_title_prefixes):
                raise Stop("skipped", "title prefix is in skip_title_prefixes")
            self._claim(st, issue, project)
            wt = self._workspace(st, issue, project, rd)
            ctx = Ctx(st, issue, project, wt, rd, complexity)
            self._stage_plan(ctx)
            self._ensure_models(ctx)
            self._stage_implement(ctx)
            self._stage_pr(ctx)
            self._stage_review(ctx)
            self._stage_ci(ctx)
            self._finish(ctx)
        except Stop as stop:
            self._handle_stop(st, rd, stop)
        except Exception as exc:
            self._handle_failure(st, rd, exc, st.stage)
        return st

    def _handle_stop(self, st: RunState, rd: Path, stop: Stop) -> None:
        st.advance(stop.stage, stop.reason)
        self._log(st, f"stopped ({stop.stage}): {stop.reason}")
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

    def _handle_failure(self, st: RunState, rd: Path, exc: Exception, prev_stage: str) -> None:
        st.advance("failed", f"{type(exc).__name__}: {exc}"[:500])
        self._log(st, f"failed at {prev_stage}: {type(exc).__name__}")
        try:
            gh.edit_labels(st.owner, st.repo, st.number, ["bship:failed"], ["bship:in-progress"])
            gh.comment(
                st.owner, st.repo, st.number,
                f"**bship failed** at stage `{prev_stage}`:\n\n```\n{shell.tail(str(exc), 30)}\n```\n"
                f"Run folder: `{rd}`",
            )
        except Exception as inner:
            self._log(st, f"label or comment failed: {inner}")
        state.save(st, rd)

    def _remove_run(self, owner: str, repo: str, number: int, project: Project) -> None:
        cfg = self.cfg
        rd = state.run_dir(cfg.workdir, owner, repo, number)
        for name in [repo, *[c for c in project.context_repos if c != repo]]:
            mirror = gitops.mirror_path(cfg.workdir, owner, name)
            if mirror.exists():
                try:
                    gitops.remove_worktree(mirror, rd / name)
                except Exception:
                    pass
        shutil.rmtree(rd, ignore_errors=True)

    def _claim(self, st: RunState, issue: gh.Issue, project: Project) -> None:
        cfg = self.cfg
        gh.edit_labels(
            st.owner, st.repo, st.number,
            ["bship:in-progress"], [cfg.trigger_label, "bship:failed", "bship:needs-human"],
        )
        board = project.board
        if board.number:
            gh.board_set_status(
                board.owner or st.owner, board.number, issue.url, board.status_field, board.in_progress
            )

    def _workspace(self, st: RunState, issue: gh.Issue, project: Project, rd: Path) -> Path:
        cfg = self.cfg
        mirror = gitops.ensure_mirror(cfg.workdir, st.owner, st.repo)
        st.branch = st.branch or f"bship/{st.number}-{gitops.slugify(issue.title)}"
        wt = rd / st.repo
        gitops.add_worktree(mirror, wt, st.branch, project.default_branch)
        for ctx_repo in project.context_repos:
            if ctx_repo == st.repo:
                continue
            m = gitops.ensure_mirror(cfg.workdir, st.owner, ctx_repo)
            gitops.add_detached(m, rd / ctx_repo, project.default_branch)
        for file in project.context_files:
            src = Path(file)
            if src.exists():
                shutil.copy2(src, rd / src.name)
        state.save(st, rd)
        return wt

    def _values(self, ctx: Ctx) -> dict[str, str]:
        st, project = ctx.st, ctx.project
        return {
            "owner": st.owner,
            "repo": st.repo,
            "number": str(st.number),
            "issue_title": ctx.issue.title,
            "issue_body": ctx.issue.body,
            "branch": st.branch,
            "base": project.default_branch,
            "run_dir": str(ctx.rd),
            "context_repos": ", ".join(project.context_repos) or "none",
            "verify_commands": _bullets(self.cfg.verify_commands(project, st.repo)),
        }

    def _plan_values(self, ctx: Ctx) -> dict[str, str]:
        plan = ctx.st.plan
        return {
            "plan": plan.get("plan_markdown", ""),
            "acceptance": _bullets(plan.get("acceptance", [])),
            "files": _bullets(plan.get("files", [])),
        }

    def _agent(self, ctx: Ctx, **kwargs) -> agent.AgentResult:
        result = agent.call(
            cfg=self.cfg, cwd=ctx.wt, add_dirs=[ctx.rd],
            timeout=self.cfg.limits.stage_timeout_sec, **kwargs,
        )
        ctx.st.cost_usd += result.cost_usd
        return result

    def _run_fix(self, ctx: Ctx, log_name: str, trigger: str, findings: str) -> dict:
        values = self._values(ctx)
        plan = self._plan_values(ctx)
        prompt = prompts.render(
            "fix", **values, plan=plan["plan"], acceptance=plan["acceptance"],
            trigger=trigger, findings=findings,
        )
        result = self._agent(
            ctx, role="fix", model=ctx.st.models["fix"], prompt=prompt, schema=agent.FIX_SCHEMA,
            read_only=False, log_path=ctx.rd / "logs" / f"{log_name}.json",
        )
        return result.data

    def _stage_plan(self, ctx: Ctx) -> None:
        st = ctx.st
        if st.reached("planned"):
            return
        self._log(st, "planning")
        prompt = prompts.render("plan", **self._values(ctx))
        plan_model = self.cfg.models.plan
        result = self._agent(
            ctx, role="plan", model=plan_model, prompt=prompt,
            schema=agent.PLAN_SCHEMA, read_only=True, log_path=ctx.rd / "logs" / "plan.json",
        )
        escalate = self.cfg.models.plan_escalate
        if (
            result.data.get("decision") == "go"
            and result.data.get("complexity") == "complex"
            and escalate != plan_model
        ):
            self._log(st, f"complex issue; planning again with {escalate}")
            plan_model = escalate
            result = self._agent(
                ctx, role="plan", model=plan_model, prompt=prompt,
                schema=agent.PLAN_SCHEMA, read_only=True,
                log_path=ctx.rd / "logs" / "plan-escalated.json",
            )
        st.plan = result.data
        (ctx.rd / "plan.md").write_text(result.data.get("plan_markdown", ""))
        if result.data.get("decision") == "needs_human":
            raise Stop("needs_human", "plan: " + result.data.get("reason", ""))
        st.complexity = ctx.complexity_override or result.data.get("complexity", "medium")
        st.models = {"plan": plan_model, **self._tier_models(st.complexity)}
        self._log(st, f"complexity {st.complexity}")
        st.advance("planned")
        state.save(st, ctx.rd)

    def _tier_models(self, complexity: str) -> dict[str, str]:
        return {role: self.cfg.model_for(complexity, role) for role in ("implement", "fix", "review")}

    def _ensure_models(self, ctx: Ctx) -> None:
        st = ctx.st
        if ctx.complexity_override and st.complexity != ctx.complexity_override:
            st.complexity = ctx.complexity_override
            st.models = {**st.models, **self._tier_models(st.complexity)}
        if not st.models:
            st.models = {"plan": self.cfg.models.plan, **self._tier_models(st.complexity)}

    def _stage_implement(self, ctx: Ctx) -> None:
        st, cfg = ctx.st, self.cfg
        if st.reached("implemented"):
            return
        self._log(st, "implementing")
        prompt = prompts.render("implement", **self._values(ctx), **self._plan_values(ctx))
        result = self._agent(
            ctx, role="implement", model=st.models["implement"], prompt=prompt,
            schema=agent.IMPL_SCHEMA, read_only=False, log_path=ctx.rd / "logs" / "implement.json",
        )
        st.impl = data = result.data
        if data.get("status") == "blocked":
            raise Stop("needs_human", "implement: " + data.get("summary", ""))
        self._verify_loop(ctx, "implement")
        if not gitops.has_changes(ctx.wt):
            raise Stop("needs_human", "implement produced no changes")
        hits = self._staged_hits(ctx)
        if hits:
            self._log(st, "forbidden markers found; running fix")
            self._run_fix(
                ctx, "fix-markers", "forbidden markers in the diff",
                "Remove these markers:\n" + "\n".join(f"- {h}" for h in hits),
            )
            self._verify_loop(ctx, "markers")
            hits = self._staged_hits(ctx)
            if hits:
                raise Stop("needs_human", "forbidden markers remain: " + "; ".join(hits[:5]))
        gitops.commit_all(
            ctx.wt, data["commit_subject"],
            data["summary"] + "\n\nCloses " + f"{st.owner}/{st.repo}#{st.number}",
            cfg.commit_trailer,
        )
        st.advance("implemented")
        state.save(st, ctx.rd)

    def _staged_hits(self, ctx: Ctx) -> list[str]:
        shell.run(["git", "-C", str(ctx.wt), "add", "-A"])
        diff = shell.run(["git", "-C", str(ctx.wt), "diff", "--cached"]).stdout
        return gitops.forbidden_hits(diff, ctx.project.forbidden_added_patterns)

    def _verify_loop(self, ctx: Ctx, context: str) -> None:
        st, limits = ctx.st, self.cfg.limits
        cmds = self.cfg.verify_commands(ctx.project, st.repo)
        if not cmds:
            return
        for attempt in range(1, limits.max_verify_attempts + 1):
            results: list[dict] = []
            failed: tuple[str, int, str] | None = None
            for cmd in cmds:
                self._log(st, f"verify: {cmd[:60]}")
                code, out = shell.run_shell(cmd, ctx.wt, limits.verify_timeout_sec)
                results.append({"cmd": cmd, "code": code, "tail": shell.tail(out, 60)})
                if code != 0:
                    failed = (cmd, code, out)
                    break
            st.verify = results
            if failed is None:
                return
            cmd, code, out = failed
            if attempt == limits.max_verify_attempts:
                raise Stop("needs_human", f"verify failed after {attempt} attempts: {cmd}")
            findings = (
                f"The command `{cmd}` failed with exit code {code}. "
                f"Output tail:\n```\n{shell.tail(out, 150)}\n```"
            )
            self._run_fix(
                ctx, f"fix-verify-{context}-{attempt}",
                f"verify failure ({context}, attempt {attempt})", findings,
            )

    def _stage_pr(self, ctx: Ctx) -> None:
        st, project = ctx.st, ctx.project
        if st.reached("pr_open"):
            return
        gitops.push(ctx.wt, st.branch)
        if st.verify:
            block = "**bship verify:** " + ", ".join(
                f"`{v['cmd'][:60]}` → {v['code']}" for v in st.verify
            )
        else:
            block = "**bship verify:** no verify commands for this repo"
        impl = st.impl
        body = (
            impl["pr_body"].strip()
            + f"\n\nCloses #{st.number}\n\n---\n" + block + "\n\n" + self.cfg.pr_footer
        )
        st.pr = gh.find_pr(st.owner, st.repo, st.branch) or gh.create_pr(
            st.owner, st.repo, st.branch, project.default_branch,
            title=impl["commit_subject"], body=body, draft=True,
        )
        gh.edit_labels(st.owner, st.repo, st.pr, [self.cfg.trigger_label], [])
        board = project.board
        if board.number:
            gh.board_set_status(
                board.owner or st.owner, board.number, ctx.issue.url, board.status_field, board.in_review
            )
        st.advance("pr_open", f"PR #{st.pr}")
        state.save(st, ctx.rd)
        self._log(st, f"opened PR #{st.pr}")

    def _commit_fix(self, ctx: Ctx, fix: dict) -> bool:
        if not gitops.has_changes(ctx.wt):
            return False
        addressed = "\n".join(f"- {a}" for a in fix.get("addressed", []))
        body = fix.get("summary", "") + (f"\n\n{addressed}" if addressed else "")
        gitops.commit_all(ctx.wt, fix.get("commit_subject", "Fix findings"), body, self.cfg.commit_trailer)
        gitops.push(ctx.wt, ctx.st.branch)
        return True

    @staticmethod
    def _fix_comment(label: str, fix: dict) -> str:
        lines = [f"**bship autofix — {label}:** {fix.get('summary', '')}", ""]
        for a in fix.get("addressed", []):
            lines.append(f"- Addressed: {a}")
        for n in fix.get("not_addressed", []):
            lines.append(f"- Not addressed: {n.get('title', '')} — {n.get('reason', '')}")
        return "\n".join(lines)

    def _stage_review(self, ctx: Ctx) -> None:
        st, cfg = ctx.st, self.cfg
        if st.reached("reviewed"):
            return
        last_fix_summary = ""
        exhausted = True
        while st.review_round < cfg.limits.max_review_rounds:
            st.review_round += 1
            n = st.review_round
            self._log(st, f"review round {n}")
            if n > 1 and st.reviews:
                prev = review.render_fix_list(st.reviews[-1].get("findings", [])) or "none"
                previous = prev + (f"\n\nLast fix summary: {last_fix_summary}" if last_fix_summary else "")
            else:
                previous = "none"
            plan = self._plan_values(ctx)
            prompt = prompts.render(
                "review", **self._values(ctx), plan=plan["plan"], acceptance=plan["acceptance"],
                impl_notes=st.impl.get("notes_for_reviewer", ""), round=str(n),
                previous_reviews=previous,
            )
            result = self._agent(
                ctx, role="review", model=st.models["review"], prompt=prompt,
                schema=agent.REVIEW_SCHEMA, read_only=True,
                log_path=ctx.rd / "logs" / f"review-{n}.json",
            )
            data = result.data
            st.reviews.append(data)
            gh.comment(st.owner, st.repo, st.pr, review.render_markdown(data, n, st.models["review"]))
            todo = review.actionable(data.get("findings", []), cfg.fix_severities)
            if not todo:
                exhausted = False
                state.save(st, ctx.rd)
                break
            if n >= cfg.limits.max_review_rounds:
                state.save(st, ctx.rd)
                break
            fix = self._run_fix(
                ctx, f"fix-review-{n}", f"AI review round {n}", review.render_fix_list(todo)
            )
            self._verify_loop(ctx, f"review-{n}")
            self._commit_fix(ctx, fix)
            last_fix_summary = fix.get("summary", "")
            gh.comment(st.owner, st.repo, st.pr, self._fix_comment(f"round {n}", fix))
            state.save(st, ctx.rd)
        if exhausted and st.reviews and review.has_blocking(st.reviews[-1].get("findings", [])):
            raise Stop("needs_human", "review rounds exhausted with blocking findings")
        st.advance("reviewed")
        state.save(st, ctx.rd)

    def _stage_ci(self, ctx: Ctx) -> None:
        st, limits = ctx.st, self.cfg.limits
        if st.reached("ci_passed"):
            return
        start = time.time()
        while True:
            summary = gh.checks_summary(gh.pr_checks(st.owner, st.repo, st.pr))
            elapsed = time.time() - start
            if summary == "pass":
                break
            if summary == "none" and elapsed > limits.ci_appear_grace_sec:
                self._log(st, "no CI checks; skip")
                break
            if summary == "fail":
                if st.ci_round >= limits.max_ci_rounds:
                    raise Stop("needs_human", f"CI still fails after {limits.max_ci_rounds} fix rounds")
                st.ci_round += 1
                k = st.ci_round
                self._log(st, f"CI failed; fix round {k}")
                logs = gh.failed_run_logs(st.owner, st.repo, st.branch)
                fix = self._run_fix(
                    ctx, f"fix-ci-{k}", f"CI failure round {k}",
                    "CI failed. Failed job log tail:\n```\n" + logs + "\n```",
                )
                self._verify_loop(ctx, f"ci-{k}")
                if not self._commit_fix(ctx, fix):
                    raise Stop("needs_human", "CI fix produced no changes")
                gh.comment(st.owner, st.repo, st.pr, self._fix_comment(f"CI round {k}", fix))
                state.save(st, ctx.rd)
                start = time.time()
            elif elapsed > limits.ci_timeout_sec:
                raise Stop("needs_human", "CI timed out")
            time.sleep(limits.ci_poll_sec)
        st.advance("ci_passed")
        state.save(st, ctx.rd)

    def _finish(self, ctx: Ctx) -> None:
        st, cfg = ctx.st, self.cfg
        gh.pr_ready(st.owner, st.repo, st.pr)
        if cfg.auto_merge:
            gh.pr_merge_auto(st.owner, st.repo, st.pr)
        gh.edit_labels(st.owner, st.repo, st.number, ["bship:ready"], ["bship:in-progress"])
        gh.edit_labels(st.owner, st.repo, st.pr, ["bship:ready"], [])
        verdict = st.reviews[-1].get("verdict", "n/a") if st.reviews else "n/a"
        m = st.models
        gh.comment(
            st.owner, st.repo, st.number,
            f"**bship shipped a PR for this issue:** #{st.pr}\n\n"
            f"- Complexity: {st.complexity} · plan: {m['plan']} · implement: {m['implement']} · "
            f"review: {m['review']} · fix: {m['fix']}\n"
            f"- Review rounds: {st.review_round} · CI fix rounds: {st.ci_round}\n"
            f"- Last review verdict: {verdict}\n"
            f"- Agent cost (reported by Claude Code): ${st.cost_usd:.2f}\n\n"
            "A human merges the PR.\n",
        )
        st.advance("done")
        state.save(st, ctx.rd)
        self._log(st, f"done: PR #{st.pr}")

    def run_many(
        self, refs: list[tuple[str, str, int]], fresh: bool = False, complexity: str | None = None
    ) -> list[RunState | None]:
        def one(ref: tuple[str, str, int]) -> RunState | None:
            try:
                return self.run_issue(*ref, fresh=fresh, complexity=complexity)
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
                        try:
                            for number, _title in gh.list_labeled(project.owner, repo, self.cfg.trigger_label):
                                refs.append((project.owner, repo, number))
                        except Exception as exc:
                            self._log_plain(f"[{repo}] list failed: {exc}")
                if refs:
                    for ref, result in zip(refs, self.run_many(refs, complexity=complexity)):
                        stage = result.stage if result else "error"
                        self._log_plain(f"[{ref[1]}#{ref[2]}] → {stage}")
                if once:
                    return
                time.sleep(interval)
        except KeyboardInterrupt:
            self._log_plain("stopping")
