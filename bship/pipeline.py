"""Issue-to-PR pipeline."""
from __future__ import annotations

import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bship import agent, gates as gates_mod, gh, gitops, prompts, review, shell, state, testproof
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
            "verify_commands": _bullets([
                f"{g.name}: {cmd}"
                for g in self.cfg.gates_for(project, st.repo) if g.name != "e2e"
                for cmd in g.run
            ]),
        }

    def _plan_values(self, ctx: Ctx) -> dict[str, str]:
        plan = ctx.st.plan
        return {
            "plan": plan.get("plan_markdown", ""),
            "acceptance": _bullets(plan.get("acceptance", [])),
            "files": _bullets(plan.get("files", [])),
            "test_strategy": plan.get("test_strategy", "behaviour_change"),
            "tests_to_add": _bullets(plan.get("tests_to_add", [])),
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
            tests_to_add=plan["tests_to_add"], trigger=trigger, findings=findings,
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
        (ctx.rd / "e2e-checks.json").write_text(json.dumps(result.data.get("e2e_checks", []), indent=2))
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
        self._gate_loop(ctx, "implement")
        if not gitops.has_changes(ctx.wt):
            raise Stop("needs_human", "implement produced no changes")
        hits = self._staged_hits(ctx)
        if hits:
            self._log(st, "forbidden markers found; running fix")
            self._run_fix(
                ctx, "fix-markers", "forbidden markers in the diff",
                "Remove these markers:\n" + "\n".join(f"- {h}" for h in hits),
            )
            self._gate_loop(ctx, "markers")
            hits = self._staged_hits(ctx)
            if hits:
                raise Stop("needs_human", "forbidden markers remain: " + "; ".join(hits[:5]))
        gitops.commit_all(
            ctx.wt, data["commit_subject"],
            data["summary"] + "\n\nCloses " + f"{st.owner}/{st.repo}#{st.number}",
            cfg.commit_trailer,
        )
        self._proof_loop(ctx, "implement", push=False)
        st.advance("implemented")
        state.save(st, ctx.rd)

    def _staged_hits(self, ctx: Ctx) -> list[str]:
        shell.run(["git", "-C", str(ctx.wt), "add", "-A"])
        diff = shell.run(["git", "-C", str(ctx.wt), "diff", "--cached"]).stdout
        return gitops.forbidden_hits(diff, ctx.project.forbidden_added_patterns)

    def _ensure_needs(self, ctx: Ctx, gate) -> None:
        st, cfg = ctx.st, self.cfg
        names = ctx.project.repos if "*" in gate.needs_repos else gate.needs_repos
        for name in names:
            if name == st.repo or (ctx.rd / name).exists():
                continue
            mirror = gitops.ensure_mirror(cfg.workdir, st.owner, name)
            gitops.add_detached(mirror, ctx.rd / name, ctx.project.default_branch)

    def _gate_loop(self, ctx: Ctx, context: str) -> None:
        st, limits = ctx.st, self.cfg.limits
        gates = self.cfg.gates_for(ctx.project, st.repo)
        if not gates:
            st.gates = []
            return
        for attempt in range(1, limits.max_verify_attempts + 1):
            entries: list[dict] = []
            failed: dict | None = None
            for gate in gates:
                if gate.only_if_glob and not gates_mod.glob_exists(ctx.wt, gate.only_if_glob):
                    reason = f"no file matches {gate.only_if_glob}"
                    self._log(st, f"gate {gate.name}: skipped ({reason})")
                    entries.append({"gate": gate.name, "status": "skipped", "reason": reason})
                    continue
                self._ensure_needs(ctx, gate)
                env = gates_mod.gate_env(gate, ctx.project, ctx.rd, st.repo, st.number, ctx.wt)
                ran = gates_mod.run_commands(gate, ctx.wt, env, lambda m: self._log(st, m))
                entries.extend(ran)
                if ran[-1]["code"] != 0:
                    failed = ran[-1]
                    break
            st.gates = entries
            if failed is None:
                return
            name = failed["gate"]
            if attempt == limits.max_verify_attempts:
                raise Stop("needs_human", f"{name} gate failed after {attempt} attempts")
            findings = (
                f"The {name} gate failed. Command `{failed['cmd']}` exited with {failed['code']}. "
                f"Output tail:\n```\n{shell.tail(failed['tail'], 150)}\n```"
            )
            if name == "e2e":
                findings += (
                    "\n\nThe e2e gate starts the full Docker stack; you cannot run it. "
                    "Fix the cause from the log."
                )
            self._run_fix(
                ctx, f"fix-gate-{context}-{attempt}",
                f"{name} gate failure ({context}, attempt {attempt})", findings,
            )

    def _proof_loop(self, ctx: Ctx, context: str, push: bool) -> None:
        st, project = ctx.st, ctx.project
        for attempt in range(1, self.cfg.limits.max_verify_attempts + 1):
            result = testproof.run_proof(self.cfg, project, ctx, lambda m: self._log(st, m))
            st.gates = [e for e in st.gates if e.get("gate") != "test proof"]
            st.gates.append({
                "gate": "test proof", "status": result.status,
                "detail": result.detail, "seconds": result.seconds,
            })
            self._log(st, f"test proof {result.status}: {result.detail}")
            if result.status != "fail" or project.test_proof.mode == "warn":
                return
            if attempt == self.cfg.limits.max_verify_attempts:
                raise Stop("needs_human", "test proof failed: " + result.detail)
            fix = self._run_fix(
                ctx, f"fix-proof-{context}-{attempt}",
                f"test proof failure ({context}, attempt {attempt})",
                result.detail + "\n\nAdd or change tests that fail on the base branch and pass with "
                "your change. Do not weaken the change to make a test fail.",
            )
            self._gate_loop(ctx, f"{context}-proof")
            self._commit_fix(ctx, fix, push=push or st.pr is not None)

    def _stage_pr(self, ctx: Ctx) -> None:
        st, project = ctx.st, ctx.project
        if st.reached("pr_open"):
            return
        gitops.push(ctx.wt, st.branch)
        block = review.render_gates_table(st.gates)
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

    def _commit_fix(self, ctx: Ctx, fix: dict, push: bool = True) -> bool:
        if not gitops.has_changes(ctx.wt):
            return False
        addressed = "\n".join(f"- {a}" for a in fix.get("addressed", []))
        body = fix.get("summary", "") + (f"\n\n{addressed}" if addressed else "")
        gitops.commit_all(ctx.wt, fix.get("commit_subject", "Fix findings"), body, self.cfg.commit_trailer)
        if push:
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
                tests_to_add=plan["tests_to_add"],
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
            self._gate_loop(ctx, f"review-{n}")
            if self._commit_fix(ctx, fix):
                self._proof_loop(ctx, f"review-{n}", push=True)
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
                self._gate_loop(ctx, f"ci-{k}")
                if not self._commit_fix(ctx, fix):
                    raise Stop("needs_human", "CI fix produced no changes")
                self._proof_loop(ctx, f"ci-{k}", push=True)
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
