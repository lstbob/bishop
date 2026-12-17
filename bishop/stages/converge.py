"""Convergence loop: bounded iterations of agent, guards and gates."""
from __future__ import annotations

import hashlib

from bishop import shell, agent, gates, gitops, guards, prompts, review, state
from bishop.graph import Stop
from bishop.stages import gates as gate_stage
from bishop.stages import tests_first


def _hashes(ctx) -> str:
    digest = hashlib.sha1()
    for wt in ctx.writable().values():
        digest.update(guards.state_hash(wt).encode())
        digest.update(shell.run(["git", "-C", str(wt), "rev-parse", "HEAD"], check=False).stdout.encode())
    return digest.hexdigest()


def _progress(ctx, n: int, trigger: str, entries: list[dict], failed: dict | None, data: dict) -> None:
    st = ctx.st
    path = ctx.rd / "progress.md"
    lines = [f"## Iteration {st.iteration} ({trigger.splitlines()[0]})", ""]
    lines.append(review.render_gates_table(entries))
    if failed:
        sig = failed.get("sig") or gates.signature(failed["gate"], failed["cmd"], failed["tail"], ctx.rd)
        lines += ["", f"Failed gate: {failed['gate']}", f"Signature: {sig}"]
    lines += ["", f"Summary: {data.get('summary', '')}", f"Next steps: {data.get('next_steps', '')}", ""]
    with path.open("a") as handle:
        handle.write("\n".join(lines) + "\n")


def _agent(f, ctx, first: bool, trigger: str, findings: str) -> dict:
    st = ctx.st
    if first:
        result = f.call(
            ctx, role="implement", model=st.models["implement"], prompt="implement",
            schema=agent.IMPL_SCHEMA, log_name=f"implement-{st.iteration}", read_only=False, session="build",
        )
    else:
        result = f.call(
            ctx, role="fix", model=st.models["fix"], prompt="converge", schema=agent.FIX_SCHEMA,
            log_name=f"converge-{st.iteration}", read_only=False,
            extra={"trigger": trigger, "findings": findings}, session="build",
        )
    return result.data


def _commit(f, ctx, subject: str, body: str) -> None:
    for wt in ctx.writable().values():
        if guards.changed_paths(wt):
            gitops.commit_all(wt, subject, body, f.cfg.commit_trailer)


def failure_findings(failed: dict) -> str:
    text = f"The {failed['gate']} gate failed. Command `{failed['cmd']}` exited with {failed['code']}."
    if failed.get("excerpt"):
        text += f"\n\nError lines that bishop found in the output:\n{prompts.untrusted('gate-errors', failed['excerpt'])}"
    if failed.get("service_logs"):
        text += f"\n\nWarnings and errors from the service logs:\n{prompts.untrusted('service-logs', failed['service_logs'])}"
    text += f"\n\nOutput tail:\n{prompts.untrusted('gate-output', shell.tail(failed.get('tail', ''), 60))}"
    if failed["gate"].startswith("e2e"):
        text += "\n\nThe e2e gate starts the full stack; you cannot run it. Fix the cause from the log."
    return text


def loop(f, ctx, trigger: str, findings: str, max_iter: int, kind: str) -> str:
    st = ctx.st
    last_sig = ""
    last_gate = ""
    last_failed: dict | None = None
    if kind == "implement" and st.impl:
        entries, failed = gate_stage.gate_pass(f, ctx)
        st.gates = entries
        state.save(st, ctx.rd)
        if failed is None:
            f._log(st, "the gates pass on the resumed run; no agent call is necessary")
            _commit(f, ctx, st.impl.get("commit_subject", f"Implement #{st.number}"), st.impl.get("summary", ""))
            return "ok"
        last_sig = gates.signature(failed["gate"], failed["cmd"], failed["tail"], ctx.rd)
        last_gate, last_failed = failed["gate"], failed
        trigger, findings = f"{failed['gate']} gate failure", failure_findings(failed)
    for n in range(1, max_iter + 1):
        st.iteration += 1
        first = not st.impl
        before = _hashes(ctx)
        data = _agent(f, ctx, first, trigger, findings)
        if first:
            st.impl = data
            if data.get("status") == "blocked":
                raise Stop("needs_human", "implement: " + data.get("summary", ""))
        reverted = tests_first.tamper_step(f, ctx, data)
        if reverted:
            f._log(st, "reverted changes to locked test files: " + ", ".join(reverted))
            st.pending_comments.append(
                "bishop reverted changes to locked test files: " + ", ".join(f"`{p}`" for p in reverted)
                + ". A test change goes through `test_issues`."
            )
        gates_pending = bool(st.tests_commit) and not st.gates
        if _hashes(ctx) == before and not gates_pending:
            if kind == "review":
                _progress(ctx, n, trigger, [], None, data)
                return "ok"
            if last_failed:
                st.detail = failure_findings(last_failed)
            raise Stop(
                "needs_human",
                f"{last_gate} gate: the fix made no progress" if last_gate
                else "implement produced no changes" if first else "the fix produced no changes",
            )
        entries, failed = gate_stage.gate_pass(f, ctx)
        st.gates = entries
        state.save(st, ctx.rd)
        _progress(ctx, n, trigger, entries, failed, data)
        if failed is None:
            subject = {
                "implement": st.impl.get("commit_subject", f"Implement #{st.number}"),
                "review": (
                    f"Address security review round {st.security_round}" if st.findings_kind == "security"
                    else f"Address review round {st.review_round}"
                ),
                "ci": "Fix CI failure",
            }[kind]
            _commit(f, ctx, subject, data.get("summary", ""))
            if kind == "review":
                st.pending_comments.append(_fix_comment(st.review_round, data))
            return "ok"
        extra = ctx.e2e.infra_patterns if failed["gate"].startswith("e2e") else None
        reason = gates.infra_reason(failed.get("tail", ""), extra)
        if reason:
            st.detail = failure_findings(failed)
            raise Stop("needs_human", f"{failed['gate']} gate: infrastructure failure, no fix by an agent: {reason}")
        sig = gates.signature(failed["gate"], failed["cmd"], failed["tail"], ctx.rd)
        if sig == last_sig:
            st.detail = failure_findings(failed)
            raise Stop("needs_human", f"{failed['gate']} gate: the fix made no progress")
        last_sig, last_gate, last_failed = sig, failed["gate"], failed
        trigger, findings = f"{failed['gate']} gate failure", failure_findings(failed)
        if reverted:
            findings += (
                "\n\nbishop reverted your changes to locked test files: " + ", ".join(reverted)
                + ". To change a test, report it in `test_issues` with the reason; a tests agent then changes it."
            )
    if last_failed:
        st.detail = failure_findings(last_failed)
    raise Stop("needs_human", f"gates still fail after {max_iter} iterations: {last_gate}")


def _fix_comment(n: int, data: dict) -> str:
    lines = [f"**bishop autofix — round {n}:** {data.get('summary', '')}", ""]
    lines += [f"- Addressed: {a}" for a in data.get("addressed", [])]
    lines += [f"- Not addressed: {x.get('title', '')} — {x.get('reason', '')}" for x in data.get("not_addressed", [])]
    return "\n".join(lines)


def _repair_test_findings(f, ctx) -> None:
    st = ctx.st
    reviews = st.security_reviews if st.findings_kind == "security" else st.reviews
    if not reviews:
        return
    locked = {p for files in st.test_files.values() for p in files}
    issues = [
        {"file": x["file"], "reason": f"{x.get('title', '')}: {x.get('fix', '')}"}
        for x in reviews[-1].get("findings", [])
        if x.get("file") in locked and x.get("severity") in f.cfg.fix_severities
    ]
    if issues:
        tests_first._repair(f, ctx, issues)
        f._log(st, f"sent {len(issues)} review findings on test files to the tests agent")


def run(f, ctx) -> str:
    st = ctx.st
    if st.findings_text:
        label = "AI security review round " + str(st.security_round) if st.findings_kind == "security" else (
            f"AI review round {st.review_round}"
        )
        trigger, findings, kind = label, st.findings_text, "review"
        st.findings_text = ""
        _repair_test_findings(f, ctx)
    else:
        trigger, findings, kind = "implement", "", "implement"
    return loop(f, ctx, trigger, findings, f.cfg.limits.max_converge_iterations, kind)
