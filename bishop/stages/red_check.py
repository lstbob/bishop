"""Red check node: the new tests must fail before the change."""
from __future__ import annotations

import time

from bishop import gates, guards, prompts, speclint
from bishop.graph import Stop
from bishop.stages import gates as gate_stage


def _unit_gate(f, ctx):
    for gate in gate_stage.project_gates(f, ctx):
        if gate.name == "unit" or gate.name.endswith(":unit"):
            return gate
    return None


def _record(st, status: str, detail: str, seconds: float = 0.0) -> None:
    st.red_check = {"gate": "red check", "status": status, "detail": detail, "seconds": seconds}


def _retry(st, message: str) -> str:
    st.red_retries += 1
    st.tests_feedback = message
    return "not_red"


def _first_error(tail: str) -> str:
    for line in tail.splitlines():
        if "error" in line.lower():
            return line.strip()[:200]
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else "no output"


def run(f, ctx) -> str:
    st = ctx.st
    strategy = st.plan.get("test_strategy", "behaviour_change")
    gate = _unit_gate(f, ctx)
    if ctx.project.test_proof.mode == "off":
        _record(st, "skipped", "test proof is off")
        return "ok"
    levels = speclint.levels_present(st.plan.get("features", []))
    if gate is None:
        _record(st, "skipped", "no unit gate for this repo")
        return "ok"
    if strategy == "behaviour_change" and "unit" not in levels:
        _record(st, "skipped", "no @unit scenarios")
        return "ok"
    env = gates.gate_env(gate, ctx.project, ctx.rd, st.repo, st.number, ctx.wt, ctx.e2e_wt)
    start = time.time()
    entries = gates.run_commands(gate, gate.run, ctx.wt, env, lambda m: f._log(st, m), base=f.gate_base_env())
    last = entries[-1]
    seconds = round(time.time() - start, 1)
    failed = last["code"] != 0
    if strategy == "behaviour_change":
        if failed:
            _record(st, "pass", guards.red_detail(last["tail"]), seconds)
            return "ok"
        if st.red_retries < 1:
            return _retry(st, "Your tests pass without the change, so they do not prove it. Make at least one fail now.")
        _record(st, "fail", "the new tests pass before the change", seconds)
        if ctx.project.test_proof.mode == "require":
            raise Stop("needs_human", "the new tests pass before the change")
        f._log(st, "the new tests pass before the change")
        return "ok"
    if not failed:
        _record(st, "pass", "the existing and new tests pass before the refactor", seconds)
        return "ok"
    if st.red_retries < 1:
        return _retry(st, "The tests must keep passing for a refactor. Output tail:\n" + prompts.untrusted("test-output", last["tail"]))
    _record(st, "fail", last["tail"], seconds)
    raise Stop("needs_human", "the tests fail on the unchanged code: " + _first_error(last["tail"]))
